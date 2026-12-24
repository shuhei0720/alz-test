# 本番の管理グループ階層と、基盤用サブスクリプションの配置。
#
# 中身は modules/management-groups にある。検証用の階層（stacks/management-groups-canary）と同じ構成を作る。
# パイプラインは、検証用の階層とそのポリシーが実環境テストに合格してから、このスタックを適用する
# （docs/adr/ADR-0027-canary-first.md）。
#
# このスタックは bootstrap の ID で apply する。サブスクリプションを管理グループの間で動かすには、
# 条件なしでロール割り当てを書ける権限が要り、それを持つのは bootstrap だけだから
# （docs/adr/ADR-0021-hierarchy-is-built-by-bootstrap.md）。

module "config" {
  source     = "../../modules/config"
  config_dir = "${path.root}/../../config"
}

module "hierarchy" {
  source     = "../../modules/management-groups"
  hierarchy  = "root"
  config_dir = "${path.root}/../../config"
}
