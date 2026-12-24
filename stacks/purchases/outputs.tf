# 何を買ったかを、apply のログに残すための出力。ほかのスタックとパイプラインは読まない。
output "reservation_orders" {
  description = "買った予約の、購入の名前から予約の注文の ID への対応。"
  value       = { for name, item in azapi_resource_action.reservation : name => item.output.properties.reservationOrderId }
}
