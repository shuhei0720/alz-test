variable "name" {
  description = "名前の、pe- の後ろに付く部分。"
  type        = string
}

variable "resource_group_id" {
  description = "置く先のリソースグループの ID。"
  type        = string
}

variable "location" {
  description = "リージョン。"
  type        = string
}

variable "tags" {
  description = "付けるタグ。"
  type        = map(string)
}

variable "subnet_id" {
  description = "置く先のサブネットの ID。"
  type        = string
}

variable "target_id" {
  description = "つなぐ相手のリソース ID。"
  type        = string
}

variable "group" {
  description = "つなぐ相手の入口の種類（blob、vault など）。"
  type        = string
}

variable "dns_zone_ids" {
  description = "名前を登録する Private DNS ゾーンの ID。"
  type        = list(string)
}

variable "retry_errors" {
  description = "待ってやり直すエラーのパターン。"
  type        = list(string)
}
