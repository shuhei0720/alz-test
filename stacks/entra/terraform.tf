terraform {
  required_version = ">= 1.17.0, < 2.0.0"

  required_providers {
    azapi = {
      source  = "Azure/azapi"
      version = "~> 2.14"
    }
    # Entra ID のオブジェクト（グループ、アプリの登録）は、Microsoft Graph にしかない（docs/adr/ADR-0002）。
    msgraph = {
      source  = "Microsoft/msgraph"
      version = "~> 0.6"
    }
  }

  # 置き場所は init のときに渡す（uv run alzkit ci backend entra）。
  backend "azurerm" {}
}

# 認証は環境変数で渡す。GitHub Actions では OIDC（ARM_USE_OIDC、ARM_CLIENT_ID）。どちらのプロバイダーも同じ変数を読む。
# azapi は、CI 用の ID とポータルの ID のオブジェクト ID を読むだけ。
provider "azapi" {
  tenant_id = module.config.tenant_id
}

provider "msgraph" {
  tenant_id = module.config.tenant_id
}
