variable "hierarchy" {
  description = "適用先の管理グループ階層。root は本番、canary は検証用。"
  type        = string

  validation {
    condition     = contains(["root", "canary"], var.hierarchy)
    error_message = "hierarchy は root か canary のどちらかにしてください。"
  }
}

variable "config_dir" {
  description = "基盤設定（platform.yaml、settings.yaml など）を置いたディレクトリ。"
  type        = string
}
