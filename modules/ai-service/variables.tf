variable "name" {
  description = "払い出しの名前。リソースグループとプロジェクトの名前に使う。"
  type        = string
}

variable "subscription" {
  description = "置く先のサブスクリプションのリソース ID。"
  type        = string
}

variable "resource_group_id" {
  description = "置く先のリソースグループの ID。"
  type        = string
}

variable "tenant_id" {
  description = "Entra ID のテナントの ID。"
  type        = string
}

variable "deployer" {
  description = "このモジュールを実行する ID。Foundry のデータの置き場所を用意するロールを渡す。"
  type        = object({ object_id = string, type = string })
}

variable "location" {
  description = "リージョン。"
  type        = string
}

variable "short_name" {
  description = "リージョンの短縮名。"
  type        = string
}

variable "tags" {
  description = "すべてのリソースに付けるタグ。"
  type        = map(string)
}

variable "subnet_ids" {
  description = "エージェント（agents）、プライベートエンドポイント（endpoints）、API Management（gateway）のサブネットのリソース ID。"
  type        = object({ agents = string, endpoints = string, gateway = optional(string) })
}

variable "dns_zone_ids" {
  description = "Private DNS ゾーンのリソース ID。キーはゾーンの名前。"
  type        = map(string)
}

variable "models" {
  description = "置くモデル。キーは、モデルの名前（配置の名前も同じ）。sku は配置の種類（処理する場所）、capacity は 1 分あたりのトークンの枠（千単位）。"
  type        = map(object({ sku = string, capacity = number }))
}

variable "tool_hosts" {
  description = "エージェントが使ってよい、外のツールの接続先（ホスト名）。"
  type        = list(string)
}

variable "projects" {
  description = <<-TEXT
    チームごとの場所。キーは、プロジェクトの名前（チームの名前）。
    display_name は表示名、group_id は使う人のグループ、callers は API Management からモデルを呼ぶアプリの ID、
    builders はコンテナーを作って置くアプリの ID、monthly_limit_usd は月の費用の上限（米ドル）。
  TEXT
  type = map(object({
    display_name      = string
    group_id          = string
    callers           = optional(list(string), [])
    builders          = optional(list(string), [])
    monthly_limit_usd = number
  }))
  default = {}
}

variable "registry" {
  description = "コンテナーの置き場を作るか。"
  type        = bool
  default     = false
}

variable "gateway" {
  description = "AI の入口（API Management）。作らないときは null。contact は、Azure からの連絡先のメールアドレス。"
  type        = object({ contact = string })
  default     = null
}

variable "retry_errors" {
  description = "待ってやり直すエラーのパターン。"
  type        = list(string)
}
