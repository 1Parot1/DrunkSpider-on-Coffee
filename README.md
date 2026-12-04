# DrunkSpider on Coffee 🕷️☕

箱と道で処理を描き、クモがたどって実行する実験的な言語です。
現在は **CLI v0.1準備版**で、正式リリースではありません。

Pythonの標準ライブラリで動きます。現時点での確認環境や制限、
Windowsでの起動方法は[実装README](drunkspider-prototype/README.md)をご覧ください。
その他の環境での動作は保証していません。

```sh
cd drunkspider-prototype
python3 drunkspider.py check test_fixtures/cafe.dso --strict-unreachable
python3 drunkspider.py run test_fixtures/cafe.dso
```

期待する実行結果：

```text
300
600
900
目標達成！閉店します
```

上の結果は変更していない固定データでの期待値です。`examples/` は編集して
遊べるサンプル、`test_fixtures/` は回帰テスト用の固定データです。
遊ぶときは `examples/cafe.dso` を編集して実行できます。故意に失敗する
修理教材もあります。詳細は実装READMEへ。

`check` は実行せず構文や道を点検するため、未定義変数や実行時の☕切れは
検出しません。☕は実行時間やメモリの上限ではなく、現行CLIは信頼できない
プログラムを安全に実行するためのサンドボックスではありません。

- [導入・使い方・制約・試用手順](drunkspider-prototype/README.md)
- [試用のお願い・返信ひな形](試用のお願い.md)（新しい試用用ZIPに同梱。以前のZIPには含まれません）
- [全体仕様メモ](DrunkSpider-on-Coffee-仕様書.md)（将来構想を含みます）
- [MIT License](LICENSE) — Copyright (c) 2026 Parot@A.

GitHubリポジトリは公開済みです。リポジトリの公開と、正式リリースの
確定は別です。作者以外による試用や正式な配布物の確認は今後の課題です。
