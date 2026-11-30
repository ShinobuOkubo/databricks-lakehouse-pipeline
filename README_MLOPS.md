# 🤖 MLOps パイプライン詳細（画像マルチタスクAI基盤）

Fashion Product Imagesデータセットを用い、**「服の種類分類（Category）」**と**「同一商品IDの特定（Product認証）」**を1つの共通バックボーンで同時に行うマルチタスクAIのE2Eパイプラインです。

## 📂 スクリプト構成と実装のポイント

| フェーズ / レイヤー | ファイル名 | 実装技術・設計のポイント |
| :--- | :--- | :--- |
| **Bronze** | `01_load_fashion_bronze.py` | S3上のZIPアーカイブから重複フォルダ（`myntradataset`）を除外し、ルート直下の `styles.csv` のみを抽出してDelta Tableへロード。 |
| **Silver** | `02_0_cleanse_fashion_image.py` | Unity Catalog Volumes上のZIPから画像を解凍せずオンメモリ直接読み込み（I/Oボトルネック解消）。`Pillow` × `Pandas UDF`（Apache Arrow）により224×224へ一斉リサイズし、欠損・破損画像（5件）を厳格に排除（44,419件格納）。 |
| **Gold** | `03_0_load_gold_ml_images.py` | AIガバナンス（説明責任・再現性）担保のため、水増し画像を物理保存するマートを構築。Free Editionの計算時間クォータを考慮し、20%サンプリング×5パターン（計約4.4万枚）で最適化。 |
| **Training** | `03_1_train_fashion_multitask_ai.py` | 前処理を含まないピュアな学習層。`MobileNetV3_Small` の転移学習（バックボーン重み固定・`num_workers=0`）によりサーバーレスCPU環境での安定・高速学習を実現し、パラメータと学習済みモデルを `MLflow` に自動登録。 |
| **Evaluation** | `04_0_evaluate_fashion_multitask_ai.py` | MLflowから最新モデルを自動ロードし、未学習の検証データ（15%）に対する分類・認証の正解率（Accuracy）を算出。結果をMLflowへ追記記録し、推論サンプルを可視化。 |

## 🛠️ 実行環境・依存ライブラリ
Databricks Free Edition（サーバーレスコンピュート）上でそのまま動作します。学習（`03_1`）および評価（`04_0`）ノートブックでは、冒頭のマジックコマンドにより以下のライブラリが自動インストールされます。
* `torch`
* `torchvision`

## 🚀 Databricks Workflows（ジョブ）実行順序
以下の5タスクを直列接続してE2Eで自動実行します。
1. `01_load_fashion_bronze.py`
2. `02_0_cleanse_fashion_image.py`
3. `03_0_load_gold_ml_images.py`
4. `03_1_train_fashion_multitask_ai.py`
5. `04_0_evaluate_fashion_multitask_ai.py`

## 📝 データ出典・ライセンス
* Kaggle [Fashion Product Images (Small)](https://kaggle.com) (CC BY-SA 4.0) ※画像実データはGit管理対象外としています。