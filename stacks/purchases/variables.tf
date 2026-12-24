variable "name" {
  description = "払い出しの名前。config/landing-zones/<名前>.yaml を読む。state は、払い出しごとに分ける。"
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,28}[a-z0-9]$", var.name))
    error_message = "払い出しの名前は、英小文字で始まる 3〜30 文字（英小文字、数字、ハイフン）にしてください。"
  }
}
