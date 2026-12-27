variable "name" {
  description = "払い出しの名前。リソースの名前に使う。"
  type        = string
}

variable "shared" {
  description = "会社で共有する一式か。"
  type        = bool
}

variable "subscription" {
  description = "置くサブスクリプションのリソース ID。"
  type        = string
}

variable "resource_group_id" {
  description = "置くリソースグループのリソース ID。"
  type        = string
}

variable "tenant_id" {
  description = "Entra ID のテナントの ID。"
  type        = string
}

variable "location" {
  description = "置くリージョン。データも、このリージョンに保存される。"
  type        = string
}

variable "tags" {
  description = "リソースに付けるタグ。"
  type        = map(string)
}

variable "account_id" {
  description = "会社の Databricks のアカウントの ID。Azure が、初めてのワークスペースと一緒に作る。"
  type        = string
}

variable "administrator_id" {
  description = "Databricks の中を作る ID（パイプラインの ID）のオブジェクト ID。"
  type        = string
}

variable "administrator_client_id" {
  description = "同じ ID の、クライアント ID。Databricks の権限は、この ID で書く。"
  type        = string
}

variable "sql_size" {
  description = "チームごとの SQL の計算の大きさ（2X-Small など）。"
  type        = string
}

variable "hosts" {
  description = "ノートブックとジョブから、外へつないでよい接続先（ホスト名）。"
  type        = list(string)
}

variable "client_ranges" {
  description = "利用者の手元の道具（Power BI Desktop、VS Code など）からつないでよい、グローバル IP アドレスの範囲。"
  type        = list(string)
}

variable "teams" {
  description = "使うチーム。キーはチームの名前、display_name は表示名、group_id と group_name はチームのグループのオブジェクト ID と名前。"
  type        = map(object({ display_name = string, group_id = string, group_name = string }))
}

variable "databricks_readable" {
  description = "Databricks の中を読めるか。PR の plan の ID（読み取り専用）は、読めない。"
  type        = bool
}

variable "retry_errors" {
  description = "待ってやり直すエラー（通信の切断と、権限の反映待ち）。"
  type        = list(string)
}
