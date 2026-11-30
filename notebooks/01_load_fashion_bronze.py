import urllib.request
import zipfile
import io
import pandas as pd
from pyspark.sql import functions as F

# --- 定数定義 ---
ZIP_URL = "https://"
LOCAL_ZIP_PATH = "/Volumes/freelance_sandbox/raw_data/fashion_tmp/fashion_data.zip"
BRONZE_TABLE = "freelance_sandbox.raw_data.fashion_annotation_raw"

def main():
    print(f"S3からZIPファイルをダウンロード中: {ZIP_URL}")
    urllib.request.urlretrieve(ZIP_URL, LOCAL_ZIP_PATH)
    
    print("ZIP内のルート直下 'styles.csv' のみをピンポイントで抽出中")
    with zipfile.ZipFile(LOCAL_ZIP_PATH, 'r') as z:
        # 'myntradataset/styles.csv' ではなく、ルート直下の 'styles.csv' を指定
        with z.open('styles.csv') as f:
            pdf_styles = pd.read_csv(f, on_bad_lines='skip')

    # Spark DataFrameへの変換     
    df_fashion_raw = spark.createDataFrame(pdf_styles)
    
    # ローカルパスを前提としたメタデータ列を付与
    df_fashion_bronze = df_fashion_raw \
        .withColumn("id", F.col("id").cast("string")) \
        .withColumn("local_image_path", F.concat(F.lit("/Volumes/freelance_sandbox/raw_data/fashion_tmp/fashion_extracted/images/"), F.col("id"), F.lit(".jpg"))) \
        .withColumn("updated_at", F.current_timestamp())
        
    print(f"Bronzeテーブル '{BRONZE_TABLE}' へ保存中...")
    df_fashion_bronze.write \
        .mode("overwrite") \
        .option("overwriteSchema", "true") \
        .saveAsTable(BRONZE_TABLE)
        
    print(f"Bronzeロード成功 総画像メタデータ件数: {df_fashion_bronze.count()} 件")

if __name__ == "__main__":
    main()