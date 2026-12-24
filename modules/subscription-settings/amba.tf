# AMBA（Azure Monitor Baseline Alerts）のアラートの置き場所と、その通知。切り替え項目 amba が有効なときだけ。
#
# アラートのルールは、ポリシー（AMBA の割り当て）が、このリソースグループに作る（名前は、割り当ての
# 既定値で渡す。modules/policy/settings.tf）。ポリシーが同じ名前で作り直そうとしても、場所とタグが
# 同じなので、何も変わらない。
#
# サブスクリプション全体を対象にするルール（ログ検索、アクティビティログなど）は、ここに置かれる。
# リソースごとのメトリックのルールは、そのリソースのリソースグループに置かれる。
#
# 通知は、AMBA のルールが出したアラートに、サービス正常性の通知と同じアクショングループを付ける
# （アラート処理ルール）。AMBA のルールは、説明で見分ける。宛先は、基盤用のサブスクリプションなら
# 基盤の担当、払い出したサブスクリプションならその責任者。利用者が自分で作ったアラートには付けない。
#
# 無効にすると、リソースグループごと消える。ほかのリソースグループに置かれたルールは、パイプラインが、
# management スタックの apply のジョブで消す（uv run alzkit amba cleanup。stacks/management/amba.tf の説明）。
# 費用は残らない（docs/adr/ADR-0044-amba.md）。

locals {
  amba = module.config.toggles.amba
}

resource "azapi_resource" "amba_group" {
  count = local.amba ? 1 : 0

  type      = "Microsoft.Resources/resourceGroups@2025-04-01"
  parent_id = var.subscription_id
  name      = local.names.amba_resource_group_name
  location  = module.config.primary_region
  tags      = module.config.tags

  body = {}

  retry = { error_message_regex = concat(module.config.retry.transport, var.retry_errors) }
}

resource "azapi_resource" "amba_notification" {
  count = local.amba ? 1 : 0

  type      = "Microsoft.AlertsManagement/actionRules@2021-08-08"
  parent_id = azapi_resource.amba_group[0].id
  name      = local.names.amba_alert_processing_rule_name
  location  = "global"
  tags      = module.config.tags

  body = {
    properties = {
      enabled     = true
      description = "AMBA のアラートを、サービス正常性の通知と同じ宛先に送る。"
      # 対象は、このサブスクリプションのリソースに出たアラート。そのうち、AMBA のルールのものだけに絞る
      # （説明が、どれかを含むもの。AMBA の通知の割り当ての「パターンのアラートだけ」と同じ見分け方）。
      scopes = [var.subscription_id]
      conditions = [
        {
          field    = "Description"
          operator = "Contains"
          values   = local.names.amba_alert_descriptions
        },
      ]
      actions = [
        {
          actionType     = "AddActionGroups"
          actionGroupIds = [azapi_resource.service_health_action_group.id]
        },
      ]
    }
  }

  retry = { error_message_regex = concat(module.config.retry.transport, var.retry_errors) }
}
