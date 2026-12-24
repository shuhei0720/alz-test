# ポリシーを、検証用の管理グループ階層に適用する。
#
# 中身は modules/policy にある。本番の階層（stacks/policy）と同じものを、先にここへ適用する。
# 定義や割り当てが Azure に受け付けられることを、本番の前に確かめるため。

module "config" {
  source     = "../../modules/config"
  config_dir = "${path.root}/../../config"
}

module "policy" {
  source     = "../../modules/policy"
  hierarchy  = "canary"
  config_dir = "${path.root}/../../config"
}
