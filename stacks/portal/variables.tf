variable "release" {
  description = "使う配布物の名前（コミット ID）。ポータルのパイプラインが、ストレージに置いてから渡す。"
  type        = string
  nullable    = false

  validation {
    condition     = can(regex("^[0-9a-f]{40}$", var.release))
    error_message = "release には、コミット ID（16 進数 40 文字）を渡す。"
  }
}
