import os
import io
import urllib.request
import zipfile
import pandas as pd
from PIL import Image, ImageFile
from pyspark.sql import functions as F
from pyspark.sql.types import StructType, StructField, StringType, BinaryType, IntegerType

ImageFile.LOAD_TRUNCATED_IMAGES = True

# --- 1. 定数定義 ---
ZIP_URL = "https://"
VOLUME_ZIP_PATH = "/Volumes/freelance_sandbox/raw_data/fashion_tmp/fashion_data.zip"

BRONZE_TABLE = "freelance_sandbox.raw_data.fashion_annotation_raw"
SILVER_TABLE = "freelance_sandbox.cleaned_data.fashion_annotation_cleaned"
TARGET_SIZE = (224, 224)

# --- 2. ZIPファイル（1ファイルのみ）の準備 ---
def ensure_zip_in_volume():
    if os.path.exists(VOLUME_ZIP_PATH):
        print("Volumes上にすでにZIPファイルが存在するため、ダウンロードをスキップします。")
        return
    print("S3からZIPファイル（1ファイル）をVolumesへダウンロード中...")
    urllib.request.urlretrieve(ZIP_URL, VOLUME_ZIP_PATH)
    print("ZIPファイルの配置完了（解凍処理はスキップ）")

# --- 3. ZIP直接読み込み用 Pandas UDF ---
output_schema = StructType([
    StructField("image_binary", BinaryType(), True),
    StructField("width", IntegerType(), True),
    StructField("height", IntegerType(), True),
    StructField("status", StringType(), False)
])

@F.pandas_udf(output_schema)
def zip_direct_resize_udf(ids: pd.Series) -> pd.DataFrame:
    results = []
    # ワーカーごとに1回だけZIPファイルを開き、中の画像をメモリへ直接読み込む
    with zipfile.ZipFile(VOLUME_ZIP_PATH, 'r') as z:
        # 存在するファイル一覧をセット化して高速検索できるようにする
        namelist_set = set(z.namelist())
        
        for img_id in ids:
            zip_internal_path = f"images/{img_id}.jpg"
            try:
                if zip_internal_path not in namelist_set:
                    results.append((None, None, None, "FILE_NOT_FOUND"))
                    continue
                
                # 解凍せず、ZIPの中から直接バイト列をメモリに展開
                img_bytes = z.read(zip_internal_path)
                
                with Image.open(io.BytesIO(img_bytes)) as img:
                    img.verify()
                    
                with Image.open(io.BytesIO(img_bytes)) as img:
                    img_converted = img.convert("RGB")
                    img_resized = img_converted.resize(TARGET_SIZE, Image.Resampling.LANCZOS)
                    
                    buffer = io.BytesIO()
                    img_resized.save(buffer, format="JPEG", quality=90)
                    results.append((buffer.getvalue(), TARGET_SIZE[0], TARGET_SIZE[1], "VALID"))
                    
            except Exception as e:
                results.append((None, None, None, f"CORRUPTED: {str(e)[:50]}"))
                
    return pd.DataFrame(results, columns=["image_binary", "width", "height", "status"])

# --- 4. メインパイプライン処理 ---
def main():
    ensure_zip_in_volume()
    
    print(f"Bronzeテーブル '{BRONZE_TABLE}' からメタデータを読み込み、ZIPから直接リサイズ中...")
    df_bronze = spark.table(BRONZE_TABLE)
    
    # id からZIP内のパスを直接参照
    df_processed = df_bronze.withColumn(
        "img_struct", 
        zip_direct_resize_udf(F.col("id"))
    )
    
    df_flat = df_processed.select(
        "id", "gender", "masterCategory", "subCategory", 
        "articleType", "baseColour", "season", "year", "usage", "productDisplayName",
        F.col("img_struct.image_binary").alias("image_binary"),
        F.col("img_struct.width").alias("width"),
        F.col("img_struct.height").alias("height"),
        F.col("img_struct.status").alias("status")
    )
    
    df_silver = df_flat.filter(F.col("status") == "VALID") \
                       .drop("status") \
                       .withColumn("updated_at", F.current_timestamp())
                       
    print(f"Silverテーブル '{SILVER_TABLE}' へ永続化中...")
    df_silver.write \
        .mode("overwrite") \
        .option("overwriteSchema", "true") \
        .format("delta") \
        .saveAsTable(SILVER_TABLE)
        
    total_bronze = df_bronze.count()
    total_silver = spark.table(SILVER_TABLE).count()
    print(f"Silver層クレンジング完了（正常格納: {total_silver} 件 / 排除: {total_bronze - total_silver} 件）")

if __name__ == "__main__":
    main()