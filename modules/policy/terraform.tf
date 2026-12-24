terraform {
  required_version = ">= 1.17.0, < 2.0.0"

  required_providers {
    # データソースだけを使う（ALZ ライブラリを読み、適用する内容を計算する）。リソースは作らない。
    alz = {
      source  = "Azure/alz"
      version = "~> 0.22.2"
    }
    azapi = {
      source  = "Azure/azapi"
      version = "~> 2.14"
    }
  }
}
