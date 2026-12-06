# DrunkSpider on Coffee 🕷️☕

箱と道で処理を描き、クモがたどって実行する実験的な言語です。
公開ブランチのPython CLIは **v0.1準備版**で、正式リリースではありません。
このローカル準備コピーではRust CLIも実験中です。Cargoパッケージ版は0.2.0ですが、
タグ付き配布物の検証と正式公開はまだ完了していません。

Pythonの標準ライブラリで動きます。現時点での確認環境や制限、
Windowsでの起動方法は[実装README](drunkspider-prototype/README.md)をご覧ください。
その他の環境での動作は保証していません。

```sh
cd drunkspider-prototype
python3 drunkspider.py check ../compat-tests/materials/cafe.dso --strict-unreachable
python3 drunkspider.py run ../compat-tests/materials/cafe.dso
```

期待する実行結果：

```text
300
600
900
目標達成！閉店します
```

上の結果は変更していない共通固定データでの期待値です。固定教材は
`compat-tests/materials/` に集約しています。`examples/` は編集して遊べるサンプルです。
遊ぶときは `examples/cafe.dso` を編集して実行できます。故意に失敗する
修理教材もあります。詳細は実装READMEへ。

`check` は実行せず構文や道を点検するため、未定義変数や実行時の☕切れは
検出しません。☕は実行時間やメモリの上限ではなく、現行CLIは信頼できない
プログラムを安全に実行するためのサンドボックスではありません。

- [導入・使い方・制約・試用手順](drunkspider-prototype/README.md)
- [Rust実行器の実験](drunkspider-rust-experiment/README.md)（Cargoパッケージ版0.2.0、正式公開前、Python版とは別）
- [変更履歴](CHANGELOG.md)（v0.2.0は未公開ドラフト）
- [試用のお願い・返信ひな形](試用のお願い.md)（新しい試用用ZIPに同梱。以前のZIPには含まれません）

## v0.2配布物の作成と検証

ソース・バイナリアーカイブは、固定したGitタグがHEADを指し、作業ツリーに変更がない状態から作ります。
Rust 1.100.1は同梱の `rust-toolchain.toml` で固定します。Python 3・Git・Cargo・GNU binutils
（`readelf`）が必要です。

```sh
python3 scripts/release_bundle.py prepare v0.2.0
python3 scripts/release_bundle.py verify v0.2.0
(cd dist && sha256sum -c SHA256SUMS)
```

`prepare` はタグのソースからソースアーカイブを、固定ターゲット向けにビルドした実行ファイルから
バイナリアーカイブを作り、両方のSHA-256を `dist/SHA256SUMS` に記録します。
バイナリ内のglibcシンボル参照上限をREADMEへ記録しますが、これはそのglibc版での実機動作確認とは
異なります。動作確認済み環境と未確認範囲はリリースノートに別途明記してください。
`verify` はソースを一時ディレクトリへ展開して、リリース補助スクリプトの単体テスト、
Python実装・Rustのテスト、共通互換テストを実行します。
共通互換テストは配布バイナリアーカイブから展開した実行ファイルを使い、別の空ディレクトリで
実行権限と `--help` の起動も確認します。ソースアーカイブ内の必須ファイルとMarkdownの
ローカルリンク先も検査します。必要環境の不足や
いずれかの失敗を成功扱いにしません。Pythonはソース配布物の互換テスト用で、Rustバイナリの
実行時依存ではありません。公開前に、検証済みタグ・コミット、対象環境とglibc試験の範囲、
最低glibcバージョンを保証しない旨、既知の差を記した日本語リリースノートを別途確認してください。
[v0.2.0リリースノートのドラフト](RELEASE_NOTES_v0.2.0.md)には、未確定項目と現在の検証状況を記録しています。
- [全体仕様メモ](DrunkSpider-on-Coffee-仕様書.md)（将来構想を含みます）
- [MIT License](LICENSE) — Copyright (c) 2026 Parot@A.

Python CLI v0.1のREADMEにある作者以外による試用は任意のフォローアップであり、
仕様書で外部試用期間を設けないとしているv0.2の公開条件ではありません。

GitHubリポジトリは公開済みですが、このv0.2準備コピーはまだ公開ブランチに
反映されていません（2026-12-06確認）。公開側はCLI v0.1準備版の状態です。
リポジトリの公開と、正式リリースの確定は別です。v0.2の正式な配布物の確認は
今後の課題です。作者以外による試用は任意のv0.1フォローアップです。
