"""ポータルのエージェント（構成の相談、問い合わせ、基盤管理者の調査）。

docs/adr/ADR-0036-agents-on-foundry-projects.md の決定に従う。

- definitions.py  定義（指示文は instructions/、ツール、モデル）。中身のハッシュを版の札にする
- foundry.py      Foundry のエージェントの版と応答。ポータルの関数の呼び出しに答えながら続ける
- tools.py        ポータルの関数。質問した人の権限で実行する
- usage.py        利用者ごとの、使える量の 2 つの枠
- conversations.py 相談。プロジェクトを選び、聞き、記録に残す
"""
