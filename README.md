# DrunkSpider on Coffee 🕷️☕

箱と道で処理を描き、クモがたどって実行する実験的な言語です。
公開ブランチのPython CLIは **v0.1準備版**で、正式リリースではありません。
Rust CLI v0.2.0はPython版とは別実装の公開版です。

`legacy` モードはPythonの標準ライブラリで動きます。Python版の `display` には
`graphemeu==0.11.0` が必要です。確認環境・制限・導入手順は
[実装README](drunkspider-prototype/README.md)をご覧ください。
その他の環境での動作は保証していません。

```sh
cd drunkspider-prototype
python3 drunkspider.py check ../compat-tests/materials/cafe.dso --strict-unreachable
python3 drunkspider.py map ../compat-tests/materials/branch.dso
python3 drunkspider.py run ../compat-tests/materials/cafe.dso
```

各CLIの版は次で確認できます。

```sh
python3 drunkspider.py --version
(cd drunkspider-rust-experiment && cargo run -- --version)
```

`--version` は単独指定です。`--help` を含むほかの引数との併用はエラーになります。
ただし、`--` より後の `--version` は位置引数として扱われ、ソースファイル名にも使えます。

配布物の通常モード（`legacy`）を別ディレクトリへ展開したコピーで確認するには、
リポジトリのルートでRust実行ファイルをreleaseビルドしてから実行します。

```sh
cargo build --release --locked --manifest-path drunkspider-rust-experiment/Cargo.toml
```

```sh
python3 scripts/verify_offline.py \
  --python-cli drunkspider-prototype/drunkspider.py \
  --rust-binary drunkspider-rust-experiment/target/release/drunkspider-rust-experiment \
  --display-source drunkspider-prototype/examples/display-spider.dso
```

Linuxで利用可能なら、同じ検査をネットワーク名前空間内で実行できます。

```sh
python3 scripts/verify_offline.py \
  --python-cli drunkspider-prototype/drunkspider.py \
  --rust-binary drunkspider-rust-experiment/target/release/drunkspider-rust-experiment \
  --display-source drunkspider-prototype/examples/display-spider.dso \
  --network-isolated
```

この検査は外部Unicodeデータの環境変数上書きを外し、`--version` と `legacy` の `check`・`run` を
別ディレクトリで実行します。`--display-source` を指定すると、同梱Unicodeデータを使った
`display` の `check`・`run` も確認します。Python CLIには検証スクリプトを起動したPython実行環境を
使います。実行環境全体のネットワーク遮断を証明するものではなく、
オフライン動作を確認するローカル手順です。`--network-isolated` は `unshare --net --map-root-user` の実行を名前空間ごとに確認し、利用できない場合は失敗扱いで止めます。外部接続先へ到達できないことだけを通常モードで確認し、ホスト全体のネットワーク遮断や全経路の証明とはしません。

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

`map` はこの準備ツリーの追加コマンドです。実行せず、行番号付きの元図と箱の
ソース列・接続元・接続先を表示し、到達不能な箱には `[unreachable]` を付けます。
v0.2.0既存配布物の機能ではありません。
一覧の列番号はUnicode表示セルではなくソースのコードポイント位置です。
`check` と同様に構文・経路の点検だけを行うため、未定義変数や実行時の☕切れは
検出しません。☕は実行時間やメモリの上限ではなく、現行CLIは信頼できない
プログラムを安全に実行するためのサンドボックスではありません。

- [導入・使い方・制約・試用手順](drunkspider-prototype/README.md)
- [Rust実行器の実験](drunkspider-rust-experiment/README.md)（Cargoパッケージ版0.4.0候補、Python版とは別。関数機能は `--experimental-functions` で試用）
- [Rust CLI v0.2.0のGitHub Release](https://github.com/1Parot1/DrunkSpider-on-Coffee/releases/tag/v0.2.0)
- [変更履歴](CHANGELOG.md)
- [試用のお願い・返信ひな形](試用のお願い.md)（新しい試用用ZIPに同梱。以前のZIPには含まれません）

## タグ付き配布物の作成と検証

ソース・バイナリアーカイブは、固定したGitタグがHEADを指し、作業ツリーに変更がない状態から作ります。
Rust 1.100.1は同梱の `rust-toolchain.toml` で固定します。Python 3（同じ環境に
`graphemeu==0.11.0` をインストール済み）・Git・Cargo・GNU binutils
（`readelf`）が必要です。タグ・Cargoのバージョン・変更履歴・`RELEASE_NOTES_vX.Y.Z.md` の版を揃えてください。

```sh
VERSION=v0.3.0
python3 scripts/release_bundle.py prepare "$VERSION"
python3 scripts/release_bundle.py verify "$VERSION"
(cd dist && sha256sum -c SHA256SUMS)
```

上の `VERSION` は対象リリースのタグに置き換えます。ソースアーカイブには同じ版の
`RELEASE_NOTES_${VERSION}.md` が必須で、既存のバージョン付きリリースノートも含まれます。
`prepare` はタグのソースからソースアーカイブを、固定ターゲット向けにビルドした実行ファイルから
バイナリアーカイブを作り、両方のSHA-256を `dist/SHA256SUMS` に記録します。
バイナリ内のglibcシンボル参照上限をREADMEへ記録しますが、これはそのglibc版での実機動作確認とは
異なります。動作確認済み環境と未確認範囲はリリースノートに別途明記してください。
`verify` はソースを一時ディレクトリへ展開して、リリース補助スクリプトの単体テスト、
Python実装・Rustのテスト、共通互換テストを実行します。
共通互換テストは配布バイナリアーカイブから展開した実行ファイルを使い、別の空ディレクトリで
実行権限と `--help` の起動も確認します。ソースアーカイブ内の必須ファイルとMarkdownの
ローカルリンク先も検査します。オフライン起動検証ではPython CLIとRust実行ファイルを別の
作業ディレクトリから実行し、それぞれシンボリックリンク経由でも `--version`、`check`、`run` を
確認します。表示サンプルを指定するリリース検証では `display` の `check` / `run` も同様に確認します。
必要環境の不足や
いずれかの失敗を成功扱いにしません。Pythonはソース配布物の互換テスト用で、Rustバイナリの
実行時依存ではありません。検証済みタグ・コミット、対象環境とglibc試験の範囲、
最低glibcバージョンを保証しない旨、既知の差は日本語リリースノートに記録してください。
- [全体仕様メモ](DrunkSpider-on-Coffee-仕様書.md)（将来構想を含みます）
- [MIT License](LICENSE) — Copyright (c) 2026 Parot@A.

Python CLI v0.1のREADMEにある作者以外による試用は任意のフォローアップであり、
仕様書で外部試用期間を設けないとしているv0.2の公開条件ではありません。

Rust CLI v0.2.0はGitHub Releaseで公開済みです。v0.3.0も
[GitHub Releaseで公開済みです](https://github.com/1Parot1/DrunkSpider-on-Coffee/releases/tag/v0.3.0)。
タグから作成したソース・バイナリアーカイブは、2026-12-21にLinux x86_64・
CPython 3.14.4・Rust 1.100.1・glibc 2.43の環境で検証とSHA-256照合に成功しました。
共通互換ケース220件も全件成功しています。この結果は検証環境での確認に限られます。
v0.4.0も[GitHub Releaseで公開済みです](https://github.com/1Parot1/DrunkSpider-on-Coffee/releases/tag/v0.4.0)。Linux x86_64向けソース・バイナリアーカイブは2026-12-26にUbuntu 26.04の単一環境で検証とSHA-256照合に成功しました。Pythonテスト549件、Rustユニットテスト179件・CLIテスト154件、共通互換ケース716件、配布補助テスト24件も成功しています。glibc 2.43環境での確認に限られ、glibc 2.34以降の実機動作を保証するものではありません。
リポジトリの公開、タグ付き候補の検証、正式な配布物の公開はそれぞれ別です。
作者以外による試用は任意のv0.1フォローアップです。

配布バイナリ検証では、展開物内の `display-spider.dso` の内容、`check`、`run`、
および同梱Unicode 18.0.0データを使った `display` の `check` / `run` を照合します。
`DRUNKSPIDER_UNICODE_DATA` が明示された場合は指定先のデータで検証します。
