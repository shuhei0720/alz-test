output "identity" {
  description = "暗号化の鍵を使う ID。ほかの部品の暗号化にも使う。鍵を使うロールを渡した後に出る。"
  value       = azapi_resource.encryption_identity
  depends_on  = [azapi_resource.encryption_role]
}

output "key_vault" {
  description = "鍵を置く Key Vault。"
  value       = azapi_resource.key_vault
}

output "key" {
  description = "暗号化の鍵。"
  value       = azapi_resource.key
}

output "storage_id" {
  description = "ストレージのリソース ID。"
  value       = azapi_resource.storage.id
}
