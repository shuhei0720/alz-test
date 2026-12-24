terraform {
  required_version = ">= 1.17.0, < 2.0.0"

  required_providers {
    azapi = {
      source  = "Azure/azapi"
      version = "~> 2.14"
    }
  }

  # 置き場所は init のときに渡す（uv run alzkit ci backend management-groups-canary）。
  backend "azurerm" {}
}

# 認証は環境変数で渡す。GitHub Actions では OIDC（ARM_USE_OIDC、ARM_CLIENT_ID）。
provider "azapi" {
  tenant_id       = module.config.tenant_id
  subscription_id = module.config.control_plane.subscription_id
}
