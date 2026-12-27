terraform {
  required_version = ">= 1.17.0, < 2.0.0"

  required_providers {
    azapi = {
      source  = "Azure/azapi"
      version = "~> 2.14"
    }
    fabric = {
      source  = "microsoft/fabric"
      version = "~> 1.16"
    }
  }
}
