terraform {
  required_version = ">= 1.17.0, < 2.0.0"

  required_providers {
    azapi = {
      source  = "Azure/azapi"
      version = "~> 2.14"
    }
    databricks = {
      source  = "databricks/databricks"
      version = "~> 1.149"
    }
    msgraph = {
      source  = "Microsoft/msgraph"
      version = "~> 0.6"
    }
    fabric = {
      source  = "microsoft/fabric"
      version = "~> 1.16"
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

# データの一式（services.data）の、Fabric の中のワークスペースと権限を作る。ない払い出しでは、何もしない。
# 認証は環境変数で渡す（FABRIC_USE_OIDC、FABRIC_CLIENT_ID）。
provider "fabric" {
  tenant_id = module.config.tenant_id
}

# Databricks の一式（services.databricks）の、Databricks の中のものを作る。ない払い出しでは、何もしない。
# 会社のアカウントにつなぎ、どのワークスペースの中かは、リソースごとに書く（provider_config）。
# 認証は環境変数で渡す（DATABRICKS_AUTH_TYPE、ARM_CLIENT_ID）。
provider "databricks" {
  host            = "https://accounts.azuredatabricks.net"
  account_id      = var.databricks_account_id
  azure_tenant_id = module.config.tenant_id
}
