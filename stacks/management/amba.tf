# AMBA（Azure Monitor Baseline Alerts。切り替え項目 amba）のうち、このスタックが持つもの。ADR-0044。
# 有効なとき、ログ検索のアラートが使う ID を作る。

# AMBA のログ検索のアラート（仮想マシンの死活、ディスクの空きなど）が、ワークスペースを読むのに使う ID。
# 最上位の管理グループでの「監視閲覧者」は、ポリシーのスタックが割り当てる
# （modules/policy/amba.tf。この ID は、ロールを割り当てられない）。
resource "azapi_resource" "amba_identity" {
  count = local.toggles.amba ? 1 : 0

  type      = "Microsoft.ManagedIdentity/userAssignedIdentities@2024-11-30"
  parent_id = azapi_resource.logs_group.id
  name      = local.resources.amba_identity_name
  location  = local.location
  tags      = local.tags

  body = {}

  retry = {
    error_message_regex = concat(module.config.retry.transport, local.retry_not_ready)
  }

  depends_on = [azapi_resource_action.provider]
}

# AMBA のルールのうち、リソースごとのメトリックのルールなどは、対象のリソースのリソースグループに置かれる。
# 割り当てを外しても消えず、費用がかかり続ける。無効なときの片付けは、このスタックの Terraform ではなく、
# パイプラインが、このスタックの apply のジョブで行う（uv run alzkit amba cleanup。src/alzkit/amba.py）。
# 割り当てが消えるまでの間に、ポリシーが同じ名前で作り直す（実環境で起きた）。state で 1 件ずつ持つと、
# 消した後、次の plan より前に作り直されたものを、消し済みと見なして残してしまう。
