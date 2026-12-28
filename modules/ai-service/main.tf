# AI の共有サービス、または、払い出し 1 つに専用の一式（docs/adr/ADR-0053-ai-service.md）。
#
# - 中心は Microsoft Foundry。エージェントの会話・ファイル・検索の索引は、Microsoft の共用の場所ではなく、
#   このサブスクリプションの Cosmos DB・ストレージ・AI Search に置く（標準のセットアップ）
# - 入口は、プライベートエンドポイントだけ。インターネットからは開けない。エージェントは、利用者の VNet の中で動く
# - 鍵やパスワードでの接続は、すべて止める。Entra ID のロールだけで使う
# - 保存データは、この一式だけの Key Vault の鍵で暗号化する（modules/encrypted-storage）
#
# 部品の設定は、基盤が保つ（外で変えても、次の実行で戻す）。利用者が足したもの（プロジェクト、モデルの配置、索引など）
# には触らない。

locals {
  # 世界で 1 つの名前に付ける番号。Key Vault・Foundry は、消しても、しばらく名前が残る（論理的な削除）。
  # 作った時刻を混ぜて、消した後に作り直しても、同じ名前にならないようにする。
  suffix = substr(sha256("${var.subscription}/${terraform_data.created.input}"), 0, 8)
  names = {
    key_vault = "kv-ai-${local.suffix}"
    storage   = "stai${local.suffix}"
    cosmos    = "cosmos-ai-${local.suffix}"
    search    = "srch-ai-${local.suffix}"
    foundry   = "aif-${local.suffix}"
    gateway   = "apim-ai-${local.suffix}"
    registry  = "crai${local.suffix}"
  }
  foundry_url = "https://${local.names.foundry}.services.ai.azure.com"

  role_ids = {
    reader                           = "acdd72a7-3385-48ef-bd42-f606fba81ae7"
    key_vault_crypto_user            = "12338af0-0e69-4776-bea7-57ae8d297424"
    key_vault_crypto_encryption_user = "e147488a-f6f5-4113-8e2d-b22465e65bf6"
    storage_account_contributor      = "17d1049b-9a84-46fb-8f53-869881c3d3ab"
    storage_blob_data_contributor    = "ba92f5b4-2d11-453d-a403-e96b0029c9fe"
    storage_blob_data_owner          = "b7e6dc6d-f1e8-4753-8033-0f276bb0955b"
    cosmos_db_operator               = "230815da-be43-4aae-9cb4-875f7bd000aa"
    search_index_data_contributor    = "8ebe5a00-799e-43f5-93ac-243d3dce84a7"
    search_service_contributor       = "7ca78c08-252a-4471-8644-bb5ff32d4ba0"
    foundry_user                     = "53ca6127-db72-4b80-b1b0-d745d6d5456d"
    log_analytics_reader             = "73c42c96-874c-492b-b04d-ab87d138a893"
    monitoring_metrics_publisher     = "3913510d-42f4-4e42-8a64-420c390055eb"
    repository_reader                = "b93aa761-3e63-49ed-ac28-beffa264f7ac"
    repository_writer                = "2a1e307c-b015-4ebd-883e-5b7698a07328"
    registry_importer                = "577a9874-89fd-4f24-9dbd-b5034d0ad23a"
  }
  role_definition_prefix = "${var.subscription}/providers/Microsoft.Authorization/roleDefinitions"
  # ロール割り当ての名前（GUID）を決めるための名前空間。変えると、割り当てが作り直しになる。
  assignment_namespace = "0d9c5f1e-6a57-4c0e-9a35-7b1f4f3f7a21"

  # 作ったばかりの ID は、Entra ID に反映されるまで少しかかる。
  retry_principal = ["PrincipalNotFound"]
  # 鍵を使うロールが効くまでの、各サービスの断り方。書き方の誤り（KeyVaultPropertiesInvalid）は、待っても直らない。
  retry_key = ["KeyVault($|[^P])", "Key Vault", "unwrapKey", "wrapKey"]
  # 同じ Foundry や API Management の中の変更は、1 つずつしか通らない。
  retry_foundry = ["RequestConflict", "AnotherOperationInProgress"]
  # プロジェクトを消した直後に Foundry を消すと、少しの間「子が残っている」と断られる
  # （modules/config の retry.children と同じ）。
  retry_children = ["CannotDeleteResource"]
  retry_gateway  = ["ServiceLocked", "PreconditionFailed", "AnotherOperationInProgress"]
  # 適用除外（stacks/landing-zones の exemptions.tf）を作った直後は、効いたり効かなかったりする（実環境で確認）。
  # 除外した 1 本に断られたときだけ、待ってやり直す。
  retry_exempted = ["Deny-Apim-Sku-Vnet"]
}

# 作った時刻。名前の番号に使う。後から変えない。
resource "terraform_data" "created" {
  input = plantimestamp()

  lifecycle {
    ignore_changes = [input]
  }
}
