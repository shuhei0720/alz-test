output "endpoints" {
  description = "利用者とアプリがつなぐ名前（HTTPS）。どれも、プライベートエンドポイントの後ろにある。"
  # 名前から決める。できあがるのを待たずに、ファイアウォールのルールに使えるように。
  value = concat(
    [for domain in ["services.ai.azure.com", "cognitiveservices.azure.com", "openai.azure.com"] : "${local.names.foundry}.${domain}"],
    var.gateway == null ? [] : ["${local.names.gateway}.azure-api.net"],
    var.registry ? ["${local.names.registry}.azurecr.io", "${local.names.registry}.${var.location}.data.azurecr.io"] : [],
  )
}
