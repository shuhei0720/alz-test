terraform {
  required_version = ">= 1.17.0, < 2.0.0"

  required_providers {
    alz = {
      source  = "Azure/alz"
      version = "~> 0.22.2"
    }
    azapi = {
      source  = "Azure/azapi"
      version = "~> 2.14"
    }
  }

  # 置き場所は init のときに渡す（uv run alzkit ci backend policy-canary）。
  backend "azurerm" {}
}

# 認証は環境変数で渡す。GitHub Actions では OIDC（ARM_USE_OIDC、ARM_CLIENT_ID）。
provider "azapi" {
  tenant_id       = module.config.tenant_id
  subscription_id = module.config.control_plane.subscription_id
}

# ALZ ライブラリを読むためだけに使う（データソースのみ。リソースは作らない）。
# 使う ALZ ライブラリの版は、lib/alz_library_metadata.json の dependencies で固定している。
provider "alz" {
  tenant_id                  = module.config.tenant_id
  subscription_id            = module.config.control_plane.subscription_id
  skip_provider_registration = true

  library_references = [
    { custom_url = "${path.root}/../../lib" },
  ]
}
