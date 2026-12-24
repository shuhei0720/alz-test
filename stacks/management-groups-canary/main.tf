# 検証用の管理グループ階層。
#
# 中身は modules/management-groups にある。本番の階層（stacks/management-groups）と同じ構成を、先にここへ作る。
# 階層の変更が Azure に受け付けられることを、本番の前に確かめるため。サブスクリプションは置かない。

module "config" {
  source     = "../../modules/config"
  config_dir = "${path.root}/../../config"
}

module "hierarchy" {
  source     = "../../modules/management-groups"
  hierarchy  = "canary"
  config_dir = "${path.root}/../../config"
}
