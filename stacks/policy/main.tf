# ポリシーを、本番の管理グループ階層に適用する。
#
# 中身は modules/policy にある。検証用の階層（stacks/policy-canary）と同じものを適用する。
# パイプラインは、検証用の階層への適用が成功してから、このスタックを適用する。

module "config" {
  source     = "../../modules/config"
  config_dir = "${path.root}/../../config"
}

module "policy" {
  source     = "../../modules/policy"
  hierarchy  = "root"
  config_dir = "${path.root}/../../config"
}

# 準拠状況の集計と修復タスクには、サブスクリプションごとにリソースプロバイダーの登録が要る。
# 登録するのは config/stacks.yaml の resource_providers にあるものだけ（plan の検査が確かめる）。
locals {
  stack = one([for stack in module.config.stacks : stack if stack.name == "policy"])
  registrations = {
    for pair in setproduct(keys(module.config.subscriptions), local.stack.resource_providers) :
    "${pair[0]}/${pair[1]}" => { subscription = pair[0], provider = pair[1] }
  }
}

resource "azapi_resource_action" "provider" {
  for_each = local.registrations

  type        = "Microsoft.Resources/subscriptions@2021-04-01"
  resource_id = "/subscriptions/${module.config.subscriptions[each.value.subscription]}"
  action      = "providers/${each.value.provider}/register"
  method      = "POST"
}
