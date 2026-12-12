import io
import pandas as pd
from PIL import Image, ImageEnhance
from pyspark.sql import functions as F
from pyspark.sql.types import StructType, StructField, StringType, BinaryType, ArrayType

# --- 1. 定数・環境定義 ---
SILVER_TABLE = "freelance_sandbox.cleaned_data.fashion_annotation_cleaned"
GOLD_TABLE = "freelance_sandbox.ec_sales_analytics.fact_fashion_gold"
SAMPLE_FRACTION = 0.20  # Free Editionの1日制限を考慮し、全体の20%を厳選

# --- 2. 画像水増し（5パターン物理生成）用 Pandas UDF の定義 ---
# 1画像につき「5要素の配列（Array）」を返すスキーマ定義（入力1行 ➔ 出力1行を維持）
item_schema = StructType([
    StructField("image_binary", BinaryType(), True),
    StructField("aug_type", StringType(), False)
])
output_schema = ArrayType(item_schema)

@F.pandas_udf(output_schema)
def generate_5_augmentations_udf(binary_series: pd.Series) -> pd.Series:
    all_rows_results = []
    
    for img_bytes in binary_series:
        row_augs = []
        try:
            img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
            
            # 1: オリジナル (ORIGINAL)
            row_augs.append({"image_binary": img_bytes, "aug_type": "ORIGINAL"})
            
            # 2: 左右反転 (FLIPPED)
            img_flipped = img.transpose(Image.FLIP_LEFT_RIGHT)
            buf_flip = io.BytesIO()
            img_flipped.save(buf_flip, format="JPEG", quality=90)
            row_augs.append({"image_binary": buf_flip.getvalue(), "aug_type": "FLIPPED"})
            
            # 3: 明るめ (BRIGHTENED)
            enhancer_b = ImageEnhance.Brightness(img)
            img_bright = enhancer_b.enhance(1.25)
            buf_bright = io.BytesIO()
            img_bright.save(buf_bright, format="JPEG", quality=90)
            row_augs.append({"image_binary": buf_bright.getvalue(), "aug_type": "BRIGHTENED"})
            
            # 4: 暗め (DARKENED)
            img_dark = enhancer_b.enhance(0.75)
            buf_dark = io.BytesIO()
            img_dark.save(buf_dark, format="JPEG", quality=90)
            row_augs.append({"image_binary": buf_dark.getvalue(), "aug_type": "DARKENED"})
            
            # 5: モノクロ調（GRAYSCALE）
            enhancer_c = ImageEnhance.Color(img)
            img_gray = enhancer_c.enhance(0.0)
            buf_gray = io.BytesIO()
            img_gray.save(buf_gray, format="JPEG", quality=90)
            row_augs.append({"image_binary": buf_gray.getvalue(), "aug_type": "GRAYSCALE"})
            
        except Exception:
            # エラー時は空リストを返し、後の explode で自然にスキップさせる
            pass
            
        all_rows_results.append(row_augs)
        
    return pd.Series(all_rows_results)

# --- 3. メインパイプライン処理 ---
def main():
    print(f"Silverテーブル '{SILVER_TABLE}' からデータをロード中...")
    df_silver = spark.table(SILVER_TABLE)
    
    print(f"累積計算時間の上限を回避するため、データを {SAMPLE_FRACTION*100}% にサンプリング中...")
    df_sampled = df_silver.sample(withReplacement=False, fraction=SAMPLE_FRACTION, seed=42)
    
    print("厳選データ（約8,800枚）に対する5パターンの物理水増しを実行中...")
    df_with_array = df_sampled.withColumn(
        "aug_array",
        generate_5_augmentations_udf(F.col("image_binary"))
    )
    
    # F.explode を使って、1行（5要素の配列）を縦に5行へ安全に展開
    df_exploded = df_with_array.withColumn("aug_struct", F.explode(F.col("aug_array")))
    
    # 物理マート用の構造へ展開
    df_gold = df_exploded.select(
        F.concat(F.col("id"), F.lit("_"), F.col("aug_struct.aug_type")).alias("gold_record_id"),
        F.col("id").alias("original_product_id"),
        "gender", "masterCategory", "subCategory", "articleType", "baseColour", "season", "year", "usage", "productDisplayName",
        F.col("aug_struct.image_binary").alias("image_binary"),
        F.col("aug_struct.aug_type").alias("augmentation_type")
    ).withColumn("created_at", F.current_timestamp())
    
    print(f"Goldテーブル '{GOLD_TABLE}' へ永続化中（合計約4.4万枚）...")
    df_gold.write.mode("overwrite").format("delta").saveAsTable(GOLD_TABLE)
    
    total_gold = spark.table(GOLD_TABLE).count()
    print(f"Gold層データマート構築完了 生成された総物理画像数: {total_gold} 件")
    spark.table(GOLD_TABLE).groupBy("augmentation_type").count().show()

if __name__ == "__main__":
    main()