# モダンデータ・MLOps統合基盤 (Databricks Unified Data & MLOps Pipeline)

Databricks Free Edition（サーバーレス環境）の制約下において、**ビジネス分析（Power BI連携）**と**画像マルチタスクAI（分類＆認証）**が同一のレイクハウス（Unity Catalog）上で安全に共存するE2Eデータプラットフォームです。

## 🧭 プロジェクト全体アーキテクチャ

```mermaid
graph TD
    subgraph "1. EC Sales パイプライン (BI分析)"
        S1[01_load_bronze_data.py] --> S2[02_0_cleanse_bronze_data.py]
        S2 --> S3[02_transform_silver_data.sql]
        S3 --> S4[03_transform_gold_data.sql]
        S4 --> BI((Power BI))
    end

    subgraph "2. MLOps パイプライン (画像マルチタスクAI)"
        M1[01_load_fashion_bronze.py] --> M2[02_0_cleanse_fashion_image.py]
        M2 --> M3[03_0_load_gold_ml_images.py]
        M3 --> M4[03_1_train_fashion_multitask_ai.py]
        M4 --> M5[04_0_evaluate_fashion_multitask_ai.py]
    end
```

## 🛠️ 共通技術スタック・設計思想
* **プラットフォーム**: Databricks Free Edition (Serverless Compute / Unity Catalog / Delta Lake / MLflow)
* **ゼロ・クレデンシャル運用**: コード内にAWSアクセスキー等の機密情報を一切保持せず、パブリックURLおよびUnity Catalogによる安全なデータ連携を実現。
* **メダリオンアーキテクチャ**: Bronze（生データ）➔ Silver（クレンジング）➔ Gold（ビジネス・AI用マート）の3層構造による品質とリネージの担保。

## 📚 各パイプラインの詳細ドキュメント
* 📊 **[EC Sales パイプライン詳細 (README_EC_SALES.md)](./README_EC_SALES.md)**: 売上データのSQL MERGE（Upsert）自動化について。
* 🤖 **[MLOps パイプライン詳細 (README_MLOPS.md)](./README_MLOPS.md)**: 画像のZIP直接読込・224x224リサイズ、説明責任を担保した物理水増しマート、MobileNetV3マルチタスク学習・評価について。