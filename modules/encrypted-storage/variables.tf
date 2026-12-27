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

variable "location" {
  description = "リージョン。"
  type        = string
}

variable "tags" {
  description = "リソースに付けるタグ。"
  type        = map(string)
}

variable "names" {
  description = "作るものの名前。key_vault と storage は、世界で 1 つの名前。"
  type        = object({ identity = string, key_vault = string, storage = string, perimeter = string })
}

variable "hierarchical" {
  description = "フォルダーを持てる形（Data Lake Storage Gen2）にするか。後から変えられない。"
  type        = bool
  default     = false
}

variable "inbound" {
  description = "境界の外から通す相手。キーはルールの名前。サブスクリプションのマネージド ID か、サービスタグで書く。"
  type = map(object({
    subscriptions = optional(list(object({ id = string })))
    serviceTags   = optional(list(string))
  }))
}

variable "assignment_namespace" {
  description = "ロール割り当ての名前（GUID）を決めるための名前空間。変えると、割り当てが作り直しになる。"
  type        = string
}

variable "retry_errors" {
  description = "待ってやり直すエラー（通信の切断と、権限の反映待ち）。"
  type        = list(string)
}

variable "retry_key" {
  description = "鍵を使うロールが効くまでの、断られ方。待ってやり直す。"
  type        = list(string)
}
