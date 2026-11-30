# Databricks notebook source
# MAGIC %pip install torch torchvision
# MAGIC dbutils.library.restartPython()

# COMMAND ----------


import io
import torch
import torch.nn as nn
import torch.optim as optim
from torch.utils.data import Dataset, DataLoader
import torchvision.models as models
import torchvision.transforms as T
from PIL import Image
import pandas as pd
import mlflow
import mlflow.pytorch

# --- 1. デバイス・定数定義 ---
device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
GOLD_TABLE = "freelance_sandbox.ec_sales_analytics.fact_fashion_gold"
BATCH_SIZE = 64  # Free Editionのコンピュート効率を最大化するバッチサイズ
EPOCHS = 5       # 累積計算時間を節約しつつ、Lossの減少推移を十分に確認できる5エポック
LEARNING_RATE = 0.001

print(f"使用デバイス: {device}")

# --- 2. PyTorch カスタムデータセット定義（物理データ読み込み専用） ---
class GoldFashionDataset(Dataset):
    """
    Gold層に「5パターン物理保存された水増し画像」をそのままストレートに読み込むためのデータセット。
    学習時にランダムな水増し処理（ロジック）は一切行わず、100%の再現性を担保する。
    """
    def __init__(self, pdf, transform=None):
        self.pdf = pdf
        self.transform = transform
        
        # 文字列ラベルをモデルが理解できる整数インデックスに変換（固定データから動的マッピング）
        self.pdf['category_idx'] = self.pdf['articleType'].astype('category').cat.codes
        self.pdf['product_idx'] = self.pdf['original_product_id'].astype('category').cat.codes
        
        self.num_categories = self.pdf['category_idx'].nunique()
        self.num_products = self.pdf['product_idx'].nunique()

    def __len__(self):
        return len(self.pdf)

    def __getitem__(self, idx):
        row = self.pdf.iloc[idx]
        
        # Gold層に永続化されている「水増し済みJPEGバイナリ」をオンメモリで高速復元
        img_bytes = row['image_binary']
        img = Image.open(io.BytesIO(img_bytes)).convert('RGB')
        
        # 純粋なテンソル変換と、モデル（MobileNet）が要求するImageNet標準の正規化のみ適用
        if self.transform:
            img = self.transform(img)
            
        label_category = torch.tensor(row['category_idx'], dtype=torch.long)
        label_product = torch.tensor(row['product_idx'], dtype=torch.long)
        
        return img, {"category": label_category, "product": label_product}

# --- 3. マルチタスクAIモデルの定義（MobileNetV3ベース） ---
class MultiTaskFashionModel(nn.Module):
    """
    共通のバックボーン（脳）から、「分類（服の種類）」と「認証（商品ID）」の
    2つの独立した出力ヘッドへ分岐するマルチタスクネットワーク
    """
    def __init__(self, num_categories, num_products):
        super(MultiTaskFashionModel, self).__init__()
        # Free Editionのサーバーレス環境に最適な軽量・超高速モデルを採用
        self.backbone = models.mobilenet_v3_small(weights=models.MobileNet_V3_Small_Weights.DEFAULT)

        # 事前学習済みの特徴抽出部分の重みを固定
        for param in self.backbone.parameters():
            param.requires_grad = False

        num_features = self.backbone.classifier[0].in_features
        
        # 特徴抽出器として使用するため、既存の単一分類器（classifier）をバイパス
        self.backbone.classifier = nn.Identity()
        
        # ヘッド1: 服の種類分類 (カテゴリ数)
        self.category_head = nn.Sequential(
            nn.Linear(num_features, 256),
            nn.ReLU(),
            nn.Dropout(0.2),
            nn.Linear(256, num_categories)
        )
        
        # ヘッド2: 商品ID認証 (ユニーク商品数)
        self.product_head = nn.Sequential(
            nn.Linear(num_features, 512),
            nn.ReLU(),
            nn.Dropout(0.3),
            nn.Linear(512, num_products)
        )

    def forward(self, x):
        features = self.backbone(x)
        return {
            "category": self.category_head(features),
            "product": self.product_head(features)
        }

# --- 4. メイン学習パイプライン ---
def main():
    print(f"物理保存済みのGoldテーブル '{GOLD_TABLE}' からデータをロード中...")
    df_gold = spark.table(GOLD_TABLE)
    
    # 物理展開済みの約4.4万件の全レコードをPandas DataFrameへ一括展開
    pdf_gold = df_gold.toPandas()
    print(f"学習用データマートのメモリ展開完了: {len(pdf_gold)} 件")
    
    # 物理データを train (85%) と val (15%) に厳密に分割
    train_pdf = pdf_gold.sample(frac=0.85, random_state=42)
    val_pdf = pdf_gold.drop(train_pdf.index)
    
    # 共通トランスフォーム定義（すでに水増し・リサイズ済みの物理データなので正規化のみ）
    base_transforms = T.Compose([
        T.ToTensor(),
        T.Normalize(mean=[0.485, 0.456, 0.406], std=[0.229, 0.224, 0.225])
    ])
    
    train_dataset = GoldFashionDataset(train_pdf, transform=base_transforms)
    val_dataset = GoldFashionDataset(val_pdf, transform=base_transforms)
    
    # num_workers=2 でマルチスレッドに読み込み、I/Oを最適化
    train_loader = DataLoader(train_dataset, batch_size=BATCH_SIZE, shuffle=True, num_workers=0)
    val_loader = DataLoader(val_dataset, batch_size=BATCH_SIZE, shuffle=False, num_workers=0)
    
    # モデル・損失関数・最適化関数の初期化
    model = MultiTaskFashionModel(train_dataset.num_categories, train_dataset.num_products).to(device)
    criterion = nn.CrossEntropyLoss()
    optimizer = optim.Adam(model.parameters(), lr=LEARNING_RATE)
    
    # --- 5. MLflow による実験管理の開始 ---
    mlflow.set_experiment("/Shared/fashion_multitask_ai_production")
    
    with mlflow.start_run() as run:
        # AIガバナンスのためのパラメータ記録（どのデータからモデルが生まれたかの監査証跡）
        mlflow.log_param("gold_table_source", GOLD_TABLE)
        mlflow.log_param("total_training_images", len(train_pdf))
        mlflow.log_param("batch_size", BATCH_SIZE)
        mlflow.log_param("epochs", EPOCHS)
        mlflow.log_param("learning_rate", LEARNING_RATE)
        
        print("純粋マルチタスク学習を開始します（I/O最適化・高再現性状態）...")
        for epoch in range(EPOCHS):
            model.train()
            running_loss = 0.0
            
            for images, labels in train_loader:
                images = images.to(device)
                targets_cat = labels["category"].to(device)
                targets_prod = labels["product"].to(device)
                
                optimizer.zero_grad()
                outputs = model(images)
                
                # 各タスクのLoss計算
                loss_cat = criterion(outputs["category"], targets_cat)
                loss_prod = criterion(outputs["product"], targets_prod)
                total_loss = loss_cat + loss_prod  # 1:1の重みで結合
                
                total_loss.backward()
                optimizer.step()
                
                running_loss += total_loss.item() * images.size(0)
                
            epoch_loss = running_loss / len(train_loader.dataset)
            print(f"Epoch [{epoch+1}/{EPOCHS}] - Total Loss: {epoch_loss:.4f}")
            
            # 各エポックのトータルLossをMLflowへリアルタイムに記録
            mlflow.log_metric("train_total_loss", epoch_loss, step=epoch)
            
        # --- 6. 成果物（モデル）のロギング ---
        print("学習完了。モデル成果物をMLflow Model Registryへ登録中...")
        mlflow.pytorch.log_model(model, name="fashion_multitask_prod_model")
        print(f"MLOps学習ジョブが正常終了しました。Run ID: {run.info.run_id}")

if __name__ == "__main__":
    main()