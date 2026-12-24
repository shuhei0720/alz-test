# Terraform の lint。モジュールとスタックのすべてに同じ規則を当てる。
# 実行: uv run alzkit terraform check（tflint があれば一緒に実行する）

config {
  # 相対パスで参照しているモジュール（modules/config など）の中も検査する。
  call_module_type = "local"
}

# terraform プラグインは tflint に同梱されている。
# 既定の recommended に加えて、命名規則と説明の必須も検査する。
plugin "terraform" {
  enabled = true
  preset  = "all"
}

# スタックは、ほとんど変数と出力を持たない（設定は config/ から読み、スタックの間は命名規則でつなぐ）。
# 持つのは、パイプラインが値を渡すスタックだけ（landing-zones、purchases、portal）。
# 空の variables.tf と outputs.tf を求める規則は使わない。
rule "terraform_standard_module_structure" {
  enabled = false
}
