# 鍵とストレージを、modules/encrypted-storage に移した。もうある一式の部品を、作り直さずに引き継ぐ。

moved {
  from = azapi_resource.encryption_identity
  to   = module.files.azapi_resource.encryption_identity
}

moved {
  from = azapi_resource.key_vault
  to   = module.files.azapi_resource.key_vault
}

moved {
  from = azapi_resource.key
  to   = module.files.azapi_resource.key
}

moved {
  from = azapi_resource.encryption_role
  to   = module.files.azapi_resource.encryption_role
}

moved {
  from = azapi_resource.storage
  to   = module.files.azapi_resource.storage
}

moved {
  from = azapi_resource.perimeter
  to   = module.files.azapi_resource.perimeter
}

moved {
  from = azapi_resource.perimeter_profile
  to   = module.files.azapi_resource.perimeter_profile
}

moved {
  from = azapi_resource.perimeter_rule
  to   = module.files.azapi_resource.perimeter_rule
}

moved {
  from = azapi_resource.perimeter_storage
  to   = module.files.azapi_resource.perimeter_storage
}

moved {
  from = azapi_update_resource.blob_service
  to   = module.files.azapi_update_resource.blob_service
}
