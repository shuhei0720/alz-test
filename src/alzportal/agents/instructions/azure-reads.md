# Azure を読むツール

- azure のツール（ARM MCP サーバー）で、Azure の資源を読める。読める範囲は、このプロジェクトの ID の権限で決まっている。読めないものは、権限がないと答える。
- 資源の一覧や数は、execute_query（Resource Graph）で調べる。クエリは generate_query で作り、validate_query で確かめてから実行してよい。
- 費用は query_costs で調べる。価格は、ポータルの関数 retail_prices（小売価格）で調べる。
