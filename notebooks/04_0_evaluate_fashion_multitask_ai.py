# Databricks notebook source
# MAGIC %pip install torch torchvision
# MAGIC dbutils.library.restartPython()

# COMMAND ----------


import io
import torch
from torch.utils.data import Dataset, DataLoader
import torchvision.transforms as T
from PIL import Image
import pandas as pd
import mlflow
import mlflow.pytorch

# --- 1. デバイス・定数定義 ---
device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
GOLD_TABLE = "freelance_sandbox.ec_sales_analytics.fact_fashion_gold"
EXPERIMENT_NAME = "/Shared/fashion_multitask_ai_production"
BATCH_SIZE = 64

print(f"使用デバイス: {device}")

# --- 2. 評価用データセット定義（学習時と全く同じラベルマッピングを再現） ---
class EvalFashionDataset(Dataset):
    def __init__(self, pdf, cat_categories, prod_categories, transform=None):
        self.pdf = pdf.copy()
        self.transform = transform
        
        # 学習時と同じカテゴリ順序（インデックス）を厳密に適用
        self.pdf['category_idx'] = pd.Categorical(self.pdf['articleType'], categories=cat_categories).codes
        self.pdf['product_idx'] = pd.Categorical(self.pdf['original_product_id'], categories=prod_categories).codes

    def __len__(self):
        return len(self.pdf)

    def __getitem__(self, idx):
        row = self.pdf.iloc[idx]
        img = Image.open(io.BytesIO(row['image_binary'])).convert('RGB')
        if self.transform:
            img = self.transform(img)
        return img, {
            "category": torch.tensor(row['category_idx'], dtype=torch.long),
            "product": torch.tensor(row['product_idx'], dtype=torch.long),
            "articleType_name": row['articleType'],
            "product_id": row['original_product_id']
        }

# --- 3. メイン評価パイプライン ---
def main():
    print(f"Goldテーブル '{GOLD_TABLE}' から評価用データを準備中...")
    pdf_gold = spark.table(GOLD_TABLE).toPandas()
    
    # 学習時と同じカテゴリ辞書を作成（インデックスのズレを防止）
    cat_categories = pdf_gold['articleType'].astype('category').cat.categories
    prod_categories = pdf_gold['original_product_id'].astype('category').cat.categories
    
    # 学習時（random_state=42, frac=0.85）と完全に同じルールで、未学習の検証用15%（val_pdf）だけを抽出
    train_pdf = pdf_gold.sample(frac=0.85, random_state=42)
    val_pdf = pdf_gold.drop(train_pdf.index)
    print(f"検証用データ（未学習データ）の抽出完了: {len(val_pdf)} 件")
    
    base_transforms = T.Compose([
        T.ToTensor(),
        T.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225])
    ])
    
    val_dataset = EvalFashionDataset(val_pdf, cat_categories, prod_categories, transform=base_transforms)
    val_loader = DataLoader(val_dataset, batch_size=BATCH_SIZE, shuffle=False, num_workers=0)
    
    # --- 4. MLflowから最新の学習済みモデルを自動取得 ---
    print(f"MLflow実験 '{EXPERIMENT_NAME}' から最新の学習済みモデルを検索中...")
    experiment = mlflow.get_experiment_by_name(EXPERIMENT_NAME)
    runs = mlflow.search_runs(experiment_ids=[experiment.experiment_id], order_by=["start_time DESC"], max_results=1)
    
    if runs.empty:
        raise ValueError("学習済みのRunが見つかりません。先に 03_1_train_fashion_multitask_ai.py を実行してください。")
        
    latest_run_id = runs.iloc[0]["run_id"]
    model_uri = f"runs:/{latest_run_id}/fashion_multitask_prod_model"
    print(f"モデルをロード中 (Run ID: {latest_run_id})...")
    
    model = mlflow.pytorch.load_model(model_uri).to(device)
    model.eval() # 推論モード（Dropoutなどを無効化）に切り替え
    
    # --- 5. 推論と正解率（Accuracy）の計算 ---
    correct_cat = 0
    correct_prod = 0
    total_samples = 0
    sample_predictions = []
    
    print("検証データに対する一斉推論・評価を実行中...")
    with torch.no_grad(): # 勾配計算をオフにして高速化＆メモリ節約
        for images, labels in val_loader:
            images = images.to(device)
            targets_cat = labels["category"].to(device)
            targets_prod = labels["product"].to(device)
            
            outputs = model(images)
            
            # 最も確率が高いクラス（インデックス）を予測結果として取得
            _, preds_cat = torch.max(outputs["category"], 1)
            _, preds_prod = torch.max(outputs["product"], 1)
            
            total_samples += images.size(0)
            correct_cat += (preds_cat == targets_cat).sum().item()
            correct_prod += (preds_prod == targets_prod).sum().item()
            
            # 最初の数件だけ、人間が目視確認するためのサンプル結果を保存
            if len(sample_predictions) < 5:
                for i in range(min(5, images.size(0))):
                    pred_cat_name = cat_categories[preds_cat[i].item()]
                    true_cat_name = labels["articleType_name"][i]
                    pred_prod_id = prod_categories[preds_prod[i].item()]
                    true_prod_id = labels["product_id"][i]
                    sample_predictions.append({
                        "正解_服の種類": true_cat_name,
                        "AI予測_服の種類": pred_cat_name,
                        "正解_商品ID": true_prod_id,
                        "AI予測_商品ID": pred_prod_id
                    })
                    
    acc_cat = (correct_cat / total_samples) * 100
    acc_prod = (correct_prod / total_samples) * 100
    
    print("\n" + "="*50)
    print(f"📊 【モデル評価レポート】 (対象枚数: {total_samples} 件)")
    print(f"  ・タスク1：服の種類分類（Category）正解率 : {acc_cat:.2f} %")
    print(f"  ・タスク2：商品ID認証（Product）   正解率 : {acc_prod:.2f} %")
    print("="*50 + "\n")
    
    # --- 6. 評価スコアをMLflowの同じRunに記録（ガバナンス・監査用） ---
    with mlflow.start_run(run_id=latest_run_id):
        mlflow.log_metric("val_category_accuracy", acc_cat)
        mlflow.log_metric("val_product_accuracy", acc_prod)
        print(f"評価指標（Accuracy）をMLflow (Run ID: {latest_run_id}) に追記記録しました。")
        
    # 目視確認用の予測サンプルテーブルを表示
    print("AIの実際の推論結果サンプル（最初の5件）:")
    display(pd.DataFrame(sample_predictions))

if __name__ == "__main__":
    main()