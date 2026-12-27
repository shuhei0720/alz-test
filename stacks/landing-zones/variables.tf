variable "name" {
  description = "払い出しの名前。config/landing-zones/<名前>.yaml を読む。state は、払い出しごとに分ける。"
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,28}[a-z0-9]$", var.name))
    error_message = "払い出しの名前は、英小文字で始まる 3〜30 文字（英小文字、数字、ハイフン）にしてください。"
  }
}

variable "platform_deployed" {
  description = <<-EOT
    基盤（policy のスタックまで）がデプロイ済みか。パイプラインが、plan の直前に読んで渡す（alzkit ci platform-deployed）。
    基盤を削除しているあいだは false になり、基盤にあるものを読む部分（適用除外の対象の割り当て、ハブ）を飛ばす。
    読む相手がないので、plan が失敗するため。そのあいだの plan は見るだけで、適用は、基盤のデプロイの後になる。
  EOT
  type        = bool
  default     = true
}

variable "fabric_readable" {
  description = <<-EOT
    データの一式（Microsoft Fabric）の中を読めるか。PR の plan の ID（読み取り専用）は、読めない。Fabric には、
    「設定だけを読む」権限がなく、読めるようにすると、チームのデータまで読めるため。パイプラインが、plan のジョブで
    false を渡し、実環境は読まずに（-refresh=false）、前の適用の控えと比べる。
  EOT
  type        = bool
  default     = true
}

variable "databricks_readable" {
  description = <<-EOT
    Databricks の一式の中を読めるか。PR の plan の ID（読み取り専用）は、読めない（fabric_readable と同じ理由）。
    パイプラインが、plan のジョブで false を渡す。
  EOT
  type        = bool
  default     = true
}

variable "databricks_account_id" {
  description = <<-EOT
    会社の Databricks のアカウントの ID。Azure が、会社で初めてのワークスペースと一緒に作る。Azure Resource Manager
    からは読めないので、パイプラインが、できたワークスペースの入口から読んで渡す（alzkit databricks account）。
    既定の値は、まだワークスペースがないときの、PR の plan のためのもの。
  EOT
  type        = string
  default     = "00000000-0000-0000-0000-000000000000"
}
