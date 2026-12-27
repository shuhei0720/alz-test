variable "name" {
  description = "払い出しの名前。リソースとワークスペースの名前に使う。"
  type        = string
}

variable "subscription" {
  description = "置くサブスクリプションのリソース ID。"
  type        = string
}

variable "resource_group_id" {
  description = "置くリソースグループのリソース ID。"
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

variable "administrator_id" {
  description = "容量の管理者にする ID（オブジェクト ID）。パイプラインの ID。ワークスペースを容量に割り当てるのに要る。"
  type        = string
}

variable "capacity" {
  description = "容量の大きさ（F2 など）。"
  type        = string
}

variable "hours" {
  description = "平日に動かす時間（日本時間の時。start から stop まで）。null なら、いつも動かす。"
  type        = object({ start = number, stop = number })
}

variable "teams" {
  description = "使うチーム。キーはチームの名前、display_name は表示名、group_id はチームのグループのオブジェクト ID。"
  type        = map(object({ display_name = string, group_id = string }))
}

variable "fabric_readable" {
  description = "Fabric を読めるか。PR の plan の ID（読み取り専用）は、Fabric の中を読めない。"
  type        = bool
}

variable "retry_errors" {
  description = "待ってやり直すエラー（通信の切断と、権限の反映待ち）。"
  type        = list(string)
}
