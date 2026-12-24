variable "config_dir" {
  description = "基盤設定（platform.yaml、settings.yaml など）を置いたディレクトリ。"
  type        = string
}

variable "subscription_id" {
  description = "設定するサブスクリプションのリソース ID（/subscriptions/<ID>）。"
  type        = string
}

variable "defender_plans" {
  description = "有効にする Defender for Cloud のプラン（設定での名前）。null なら、全体の既定（プロファイルの defender_plans）。"
  type        = list(string)
  default     = null
}

variable "owner" {
  description = "払い出しの責任者のメールアドレス。基盤用のサブスクリプションでは null。"
  type        = string
  default     = null
}

variable "retry_errors" {
  description = "待ってやり直すエラー（登録したばかりのリソースプロバイダーが、まだ反映されていないときなど）。"
  type        = list(string)
}
