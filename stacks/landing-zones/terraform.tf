terraform {
  required_version = ">= 1.17.0, < 2.0.0"

  required_providers {
    azapi = {
      source  = "Azure/azapi"
      version = "~> 2.14"
    }
    msgraph = {
      source  = "Microsoft/msgraph"
      version = "~> 0.6"
    }
  }

  # 置き場所は init のときに渡す（uv run alzkit ci backend landing-zones --instance <名前>）。
  backend "azurerm" {}
}

# 認証は環境変数で渡す。GitHub Actions では OIDC（ARM_USE_OIDC、ARM_CLIENT_ID）。
# リソースの置き場所は、どれも ID で指定する。既定のサブスクリプションには何も作らない。
provider "azapi" {
  tenant_id = module.config.tenant_id
}

# チームのグループと、チームのアプリのサービスプリンシパルを読むだけ（Microsoft Graph には何も作らない）。
provider "msgraph" {
  tenant_id = module.config.tenant_id
}
