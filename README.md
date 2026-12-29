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
- [Rust実行器の実験](drunkspider-rust-experiment/README.md)（Cargoパッケージ版0.5.0、Python版とは別。関数機能は `--experimental-functions` で試用）
- [Rust CLI v0.2.0のGitHub Release](https://github.com/1Parot1/DrunkSpider-on-Coffee/releases/tag/v0.2.0)
- [Rust CLI v0.5.0のGitHub Release](https://github.com/1Parot1/DrunkSpider-on-Coffee/releases/tag/v0.5.0)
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
v0.5.0も[GitHub Releaseで2026-12-29に公開済みです](https://github.com/1Parot1/DrunkSpider-on-Coffee/releases/tag/v0.5.0)。タグ付きソース・バイナリアーカイブとSHA-256はLinux x86_64、CPython 3.14.4、Rust 1.100.1、glibc 2.43の環境で検証しました。
リポジトリの公開、タグ付き候補の検証、正式な配布物の公開はそれぞれ別です。
作者以外による試用は任意のv0.1フォローアップです。

## v0.5.0

v0.5.0は、v0.4.0で実験的に導入した関数機能についてPython版・Rust版の共通範囲を整理し、2026-12-29に公開した版です。`--experimental-functions` は引き続き実験機能であり、安定機能への一括昇格は行いません。公開対応範囲は、同期関数、引数・既定値・戻り値、共有リストの参照・変更・コピー、文字列とリストの添字・スライス、選択したUnicode文字列処理（`toUpper`・`toLower`・`normalizeNFC`およびUnicodeコードポイント単位の文字列操作）です。Python実行環境とRustのUnicode 18.0.0データの差により、新しい文字の結果は完全一致を保証しません。モジュール、並行処理、3次元マップは対象外です。詳しくは[全体仕様メモ](DrunkSpider-on-Coffee-仕様書.md)をご覧ください。

2026-12-29の検証では、共通互換ケース963件が成功しました。開発コーパスとして集計している243件は、IDに`v05`を含む関数fixture217件、input-file系18件、SpiderCam系8件です。この分類はfixture名に基づく便宜的な集計であり、正式なfixtureタグではありません。

同じ検証では、Pythonテスト549件、Rust通常テスト334件、Rust ignored parityテスト87件も成功しています。これらは記載の検証環境での結果であり、他環境での動作を保証するものではありません。既知の実装差と検証条件は[変更履歴](CHANGELOG.md)と[Rust実験README](drunkspider-rust-experiment/README.md)を参照してください。

`v0.5.0`タグから作成したソース・バイナリアーカイブは、2026-12-29にLinux x86_64、CPython 3.14.4、Rust 1.100.1、glibc 2.43の環境で展開・検証し、SHA-256照合に成功しました。配布物と検証条件は[GitHub Release](https://github.com/1Parot1/DrunkSpider-on-Coffee/releases/tag/v0.5.0)から確認できます。

成功した共通fixture数だけでは機能全体の網羅を示しません。IDに`v05`を含む関数fixture217件は、終了コード0を期待するものが124件、エラーを期待するものが93件で、`map`は3件、`check`は2件です。正常な`run`では、関数呼び出しを通じたUnicode文字列のスライス・大文字変換・NFC正規化、リストの添字・スライス、浅いコピー後の外側リスト独立と入れ子リスト共有に加え、既定値の副作用も含めてこれらを組み合わせる経路を確認します。この検証結果を根拠として、上記のv0.5公開対応範囲を確定します。v0.5は引き続き`--experimental-functions`の実験機能として提供します。

配布バイナリ検証では、展開物内の `display-spider.dso` の内容、`check`、`run`、
および同梱Unicode 18.0.0データを使った `display` の `check` / `run` を照合します。
`DRUNKSPIDER_UNICODE_DATA` が明示された場合は指定先のデータで検証します。
