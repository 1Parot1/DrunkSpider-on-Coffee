# DrunkSpider on Coffee: CLI v0.1準備版

図で描いた道をクモが歩く、小さな実験言語です。
**2026-12-03：作者の確認により試作卒業、CLI版v0.1の公開準備へ移行しました。**
GitHubリポジトリは公開済みですが、正式リリースはまだ確定していません。
新機能はいったん止め、現在の範囲の再現性と
説明を整えます。ソース・CLI・Python APIの将来の互換性は保証していません。

[全体仕様メモ](../DrunkSpider-on-Coffee-仕様書.md) は将来構想も含みます。
実際の対応範囲はこのREADMEとテストを基準にしてください。

## 導入と最初の実行

現在の準備版について確認できている環境は次のとおりです。

| 環境 | 確認内容 |
|---|---|
| Linux・CPython 3.14.4 | ローカルで全テスト、カフェの実行・観察などを確認 |
| Windows ARM・Python 3.13.9 | 作者から、カフェの点検・実行・一歩送りと全テストの成功を報告 |

Windowsの結果は作者の報告によるもので、こちらで直接検証したものではありません。
WindowsのOSバージョンとPythonの実装は未記録です。これらの確認は他の
Windows機やPythonバージョン、macOSなどの動作保証ではありません。
通常の `legacy` モードはPython標準ライブラリだけで動き、外部パッケージやUnicodeデータは不要です。
UTF-8のソースと、日本語・罫線・絵文字を表示できるターミナルを用意してください。
表示できることと、後述のUnicode座標制限がないことは別です。

受け取った `drunkspider-prototype` フォルダーを開き、その中で実行します。
ソース一式のZIP、またはGitHub用の準備コピーから起動します。
インストーラーや公開パッケージはありません。
以下の `python3` は確認済みのPythonを指すものとします。

```sh
cd drunkspider-prototype
python3 drunkspider.py --help
python3 drunkspider.py check ../compat-tests/materials/cafe.dso --strict-unreachable
python3 drunkspider.py map ../compat-tests/materials/branch.dso
python3 drunkspider.py run ../compat-tests/materials/cafe.dso
python3 drunkspider.py check examples/display-spider.dso --coordinate-mode display
python3 drunkspider.py run examples/display-spider.dso --coordinate-mode display
```

### 実験的なUnicode表示セル座標

`--coordinate-mode display` は、Unicode表示幅を使う開発用の実験機能です。
省略時は従来どおり `legacy` で、Unicodeデータや追加パッケージを読み込みません。
開発ツリーと今後の配布アーカイブでは、必要なUnicode 18.0.0データを
リポジトリ直下の `unicode-data/18.0.0/` に固定して同梱し、実行時のダウンロードなしで使います。
各データファイルはSHA-256を検証し、Unicode Licenseはデータと一緒に配布します。
`DRUNKSPIDER_UNICODE_DATA` を指定した場合は同梱データの代わりに指定先を検証します。
v0.3ではUnicode 18.0.0を採用しますが、公開済みv0.1/v0.2の互換範囲には含まず、
正式対応はv0.3の配布・検証完了まで保証しません。

Python版には `graphemeu==0.11.0` が必要です。依存パッケージを事前に導入すれば、
`display` の実行時にインターネット接続は必要ありません。

```sh
pip install graphemeu==0.11.0
python3 drunkspider.py check path/to/program.dso --coordinate-mode display
```

幅規則は対応範囲を限定した実験です。対応外・幅不明のクラスタはエラーとなり、
`legacy` へ自動で切り替わりません。診断位置とSpiderCamのソース位置は引き続き
コードポイント基準です。SpiderCamを `display` で実行すると、端末の描画幅とのずれがありうることを
最初のフレームで一度案内します。行末直後の診断では、行末境界を `>><<` として表示し、
存在しない文字を問題箇所にはしません。幅の対象・データの出典と検証範囲は
[`scripts/unicode-experiment/README.md`](../scripts/unicode-experiment/README.md) を参照してください。

構文記号はソース上のコードポイントをそのまま照合します。結合記号や異体字セレクターを
`]`・演算子・`☕`・`🕸`に付けても構文記号としては認識せず、既存の構文エラーになります。
文字列内の結合記号は内容として扱います。
`display` で道の記号にVS15/VS16が付いた場合は、未定義の表示指定と単独クラスタ要件を
まとめて診断します。表示列とコードポイント位置を示し、`legacy` の診断は従来どおりです。

`display` の箱幅は、Unicodeエスケープを復元した後の値ではなく、ソース上の記号列から計算します。
例えば直接書いた `漢` は表示列9〜10を占める1つの幅2クラスタです。一方、
`\u{6F22}` は8個のASCII文字として幅を計算します。どちらも `run` の出力値は `漢` ですが、
配置は異なります。次の2例は別々に実行してください。

```text
[☕ = 0]
         [start]
         ↓
[chirp("漢")]→[end]
```

列10への接続は `漢` の途中セルなのでエラーです。エスケープ表記では列10が `u` となるため、
同じ道の位置で接続できます。

```text
[☕ = 0]
         [start]
         ↓
[chirp("\u{6F22}")]→[end]
```

同じ箱に幅2の文字が続く場合も、各クラスタの表示列範囲を個別に診断します。
例えば2つ目の `漢` は表示列11〜12を占め、列12への縦接続は途中セルとして拒否されます。

```text
[☕ = 0]
[start]
↓
[chirp("漢漢")]
           ↓
           [end]
```

WindowsでPython Launcherを使う場合、上の `python3` を `py -3.13` に
置き換えて実行できます（Python 3.13がLauncherに登録されている場合）。
`py -3.13 --version` で使用するバージョンを確認してください。

固定データでの期待出力は `300`・`600`・`900`・`目標達成！閉店します` の4行です。
ファイル指定なしで `python3 drunkspider.py --version` を実行すると、
DrunkSpiderの準備版と実験的なUnicode表示版を確認できます。
`check` は問題がなければ無表示です。固定教材は `../compat-tests/materials/` に
集約しています。これらのファイルは変更せず、
自分で遊ぶときは `examples/cafe.dso` を編集して `run` してください。
配布時にはこのフォルダー全体が必要です。全体仕様メモへのリンクも含めて
共有する場合は、一つ上の階層の仕様書も添えてください。

## ソースZIPとライセンス

GitHub用の手元コピーや展開後のフォルダーにはZIP自体を含めていません。
以下は以前作成した準備版ZIPの記録であり、他のZIPの検証結果ではありません。

配布確認用ファイル名は `drunkspider-v0.1-preview-windows-report.zip` です。
作成時点では正式公開版ではなく、アップロードもしていませんでした。
元の `drunkspider-v0.1-preview.zip` はWindowsでの確認結果を記録する前の版です。
Windowsでの作者の報告は元の準備版についてのもので、この記録入りZIP自体を
Windowsで再テストしたことを意味しません。
ZIPは作成時点のスナップショットです。この作業フォルダーのREADMEに追記した
公開案・残課題や、GitHub用コピーで進めている仕様メモの修正は、
作成済みZIPには自動反映されません。
ZIPを展開すると `drunkspider-v0.1-preview/` の中に仕様書と
`drunkspider-prototype/` があり、既存の相対リンクを維持しています。
実行時は後者のフォルダーへ移動してください。

著作権表示は **Copyright (c) 2026 Parot@A.**、
ライセンスは [MIT License](LICENSE) です。同梱のソース・教材・テスト・
ドキュメント（全体仕様メモを含む）に適用します。Unicode公式データには別途
`unicode-data/18.0.0/LICENSE.txt` のUnicode Licenseが適用されます。
それぞれの著作権表示と許諾表示を保持する条件で再配布します。

ZIPには実行器・README・LICENSE・テスト・固定データ・初期教材・仕様書を
入れます。新しい試用用ZIPにはトップREADMEと試用案内も含めます。
仮想環境・キャッシュ・ログ・編集途中の教材・ZIP自身は入れません。
`examples/` の初期教材は `../compat-tests/materials/` を基準に用意するので、作業中の
`examples/` を上書きしません。飼育入門は初期☕3杯で同梱します。
PythonテストとRustテストが読む共通教材は `compat-tests/materials/` に一元化しています。
ZIP内でもトップ階層に `compat-tests/materials/` を配置し、`drunkspider-prototype/`
との相対位置を保ってください。

故意に失敗する教材は `broken_path.dso`（点検時2）、
`missing_variable.dso` と `typo_variable.dso`（実行時1）です。
`comments.dso` と `unreachable.dso` は通常は警告付きで成功、
`--strict-unreachable` では2になります。それ以外の初期教材は通常実行で成功します。

## v0.1で固定する範囲

この表はCLI v0.1準備版の対応範囲を示します。v0.2では言語機能を追加せず、この表の範囲を公開候補版のテストとともにPython版・Rust版の共通互換範囲として固定します。この表にない機能や、[全体仕様メモ](../DrunkSpider-on-Coffee-仕様書.md)にある将来構想はv0.2の互換対象ではありません。

v0.2の互換テストでは終了コード・標準出力・実行結果に加え、SpiderCam自動観察・一歩送りのフレームと案内も両実装で一致させます。標準エラー上の診断文は、事前に再現条件を文書化した文言・整形の差に限り許容します。エラー種別と診断対象のソース位置は一致させます。

互換性はCLIを外部から実行した観測結果で判定します。Python版の内部関数単位のテストをRust版へ一対一で移す必要はありませんが、各実装の単体テストはそれぞれ維持します。共通ケースの正本はリポジトリ直下の `compat-tests/` に置き、両版から同じ入力データとケース定義を参照します。既存のPython・Rust fixtureのうち両版で使うケースは `compat-tests/` に集約し、実装側に重複コピーを残しません。実装固有の単体テストだけに使うfixtureは各実装側に残します。初回移行ではv0.2の固定範囲とその境界・異常系を対象とし、範囲外の既存比較ケースは各実装側の実験テストとして残してv0.2の互換判定を阻害しません。ケース定義はJSONとし、ソース、指定する標準入力、期待出力などのデータはケース定義からの相対パスで参照する個別ファイルに分けます。各ケース定義にはCLI引数、標準入力の扱い（EOFまたは入力データファイル）、期待終了コードも記録し、同じ条件で両版を実行します。主要ケースには両版の比較と独立した期待結果も固定します。標準出力とSpiderCam表示は期待ファイルと改行を含めてバイト単位で照合します。診断は文言差を許容するため、全文の期待ファイルではなくエラー種別と診断位置を検証します。最低限、基本正常系、分岐の両経路、☕消費境界、代表的な構文・接続エラー、未定義変数などの実行時エラー、到達不能検査、SpiderCamの正常完了と `q`・EOF・SIGINTによる中断を対象とし、SIGINTは待機中に送って終了コード130・非正常終了を確認します。その他は固定入力による両版の差分比較で網羅します。各ケースには有限の既定タイムアウトを設け、重いケースだけ個別に長くできます。超過はテスト失敗として記録して残ったプロセスを終了します。これはテスト用の上限であり、CLIの実行時間制限ではありません。診断位置は行番号と1始まりのコードポイント位置で比較します。

v0.2の共通互換ケースはPython標準ライブラリのみを使うランナーがJSON定義を読み、Python CLIとRust CLIを実行・比較します。既存のRust `parity.rs` は共通コーパスへ移行しない範囲外ケースの実験比較用に残し、v0.2の互換判定には含めません。

ケース定義JSONは1ケースにつき1ファイルとし、`compat-tests/<case-name>/case.json` として置きます。ケース固有の標準入力・期待値などは同じケースフォルダー内に置き、JSONからの相対パスで参照します。固定教材の共通ソースは `compat-tests/materials/` に一元化し、ケースJSONから `../materials/<file>` として参照します。ランナーはすべての参照先が `compat-tests/` の外へ出ないことを検証します。

`compat-tests/run.py` はPython標準ライブラリだけを使い、Rust CLIをビルドしてから各ケースをPython版・Rust版の両方で実行します。終了コード・標準出力・SpiderCam自動観察と一歩送りは期待データとバイト単位で照合し、診断は分類・行・列を比較します。ケースごとのタイムアウト既定値は5秒です。固定教材15本それぞれに通常点検と実行のケースを設け、教材ファイルの追加・削除時に対応ケースの不足も検出します。CLIヘルプと不正呼び出し、接続エラー、到達不能警告と厳格検査、☕消費境界と☕切れ、実行時エラー、SpiderCamの正常完了・`q`・EOF・SIGINT中断も共通ケースに収録しています。SIGINTケースは待機案内が表示された状態で割り込み、OSの終了コード表現をシェル慣例の `128 + signal` に正規化して130を確認し、`finished` が出ないことを検証します。

リポジトリのトップディレクトリから、Rust単体テストと共通互換テストを続けて実行します。どちらかが失敗した場合、後続のテストを成功扱いにはしません。

```sh
cargo test --locked --manifest-path drunkspider-rust-experiment/Cargo.toml && python3 compat-tests/run.py
```

CLIの互換テストには `--help` と不正なコマンド・引数も含めます。ヘルプは公開コマンド・フラグと説明内容を一致させますが、実行ファイル名や表示整形は一致を要求しません。不正呼び出しは終了コード・エラー分類を一致させ、診断文の差は他の診断と同じ規則で扱います。

各ケースの作業ディレクトリを固定し、両版へ同じ相対パスを渡します。ファイル解決と診断に含まれるファイル名を同じ条件で比較できます。

診断には警告も含めます。両版でエラー／警告の別・具体的な分類と対象ソース位置を一致させ、文言・整形の差だけを事前に記録して許容します。

候補版の互換判定はLinux x86_64・GNU/glibc上で行い、ディストリビューション、glibc、CPython、Rust、Cargoの正確な版を記録します。Python版との比較には固定したCPython版を使います。他のPython版は個別に検証して明記しない限り、互換テスト済みとは扱いません。

比較時はUTF-8環境を明示し、Python CLIに `PYTHONIOENCODING=utf-8` を設定します。端末表示やテキストモードの改行変換を介さず、標準出力とSpiderCam表示のバイト列を期待ファイル・相手側の出力と直接比較します。ロケールと文字コード関連の設定も候補版に記録します。

基準の優先順位は、READMEで明示した対応範囲と公開動作、共通ケースの固定期待値、これらに定めのない範囲での候補版Python CLIの挙動です。Python版がREADMEや固定期待値と食い違う場合、その挙動をRust版へそのまま移しません。候補版を固定する前にPython版を修正して両版を再検証するか、仕様と期待値を明示的に見直します。

公開前にはRust単体テストとPython/Rust共通互換テストを一括実行する必須コマンドをREADMEに記載します。source.tar.gzの展開先でも実行し、テスト失敗や必要環境の不足を成功扱いでスキップしません。

そのためsource.tar.gzには比較対象となるPython CLI v0.1の参照実装と必要なテスト資産を同梱します。PythonはRustバイナリの実行時依存ではなく、ソース配布物の互換検証にだけ使います。

source.tar.gzには全体仕様メモも含め、トップレベルREADMEから参照できる状態にします。将来構想がv0.2の実装範囲ではないことを示す説明も同梱版に含めます。

| 項目 | 今回の範囲 |
|---|---|
| 実行 | 1匹のクモ、UTF-8のソースファイル（サンプル拡張子 `.dso`）、先頭の☕設定0〜10000 |
| 経路 | 四方向の矢印、6種類の線・角、ラベル付き分岐、接続検証 |
| 命令 | `start`・`end`・`web`/`🕸`・代入・`chirp`・`if`・`while` |
| 値と条件 | ASCII変数名、非負整数リテラル、単一加算、単一数値比較と真偽リテラル |
| 文字列 | `chirp`の文字列リテラル。文字列変数や連結は未対応 |
| 道具 | `check`・`run`・SpiderCam自動/一歩送り・到達不能の厳格設定 |
| 診断 | 構文/接続、未到達警告、未定義変数と名前候補、☕切れ |
| 制限 | 座標はコードポイント位置。正式なUnicode表示セル座標ではない |

`while`のtrue出口だけが☕を消費し、`if`は消費しません。
☕を消費しない閉路は静的に拒否しますが、☕はCPU時間やメモリの上限ではありません。
未対応機能は末尾の「Remaining limitations」を参照してください。
GUI・Rust化・減算/乗算・関数・並行処理は今回の公開条件に追加しません。
CLIは指定されたソースファイルを読み込むため、拡張子が `.dso` かどうかは検査しません。
`.dso` はサンプルと固定データで使う拡張子です。

## コマンド早見表

```sh
python3 drunkspider.py check examples/cafe.dso
python3 drunkspider.py map examples/branch.dso
python3 drunkspider.py run examples/cafe.dso
python3 drunkspider.py run examples/cafe.dso --spidercam
python3 drunkspider.py run examples/cafe.dso --spidercam-step
python3 drunkspider.py check examples/cafe.dso --strict-unreachable
```

`map` は元図を行番号付きで表示し、実行箱のソース列・接続元・接続先を一覧にします。
この列番号はUnicode表示セルではなくコードポイント位置です。`map` は実行しません。
到達不能な箱は一覧に `[unreachable]` と表示し、従来どおり警告も標準エラーへ出します。
これは準備ツリーに追加したコマンドで、v0.2.0既存配布物の機能ではありません。
`chirp`だけが実行時の標準出力を使い、診断・警告・SpiderCamは標準エラーを使います。
`check`・`run` の `--no-source-context` は診断・警告のソース行と目印を省きます。
`display` で箱の表示幅を判定できない場合も、位置と原因となった箱のコードポイント一覧は残ります。
幅不明の箱がある行が箱と空白だけで、隣接行に矢印・ワイヤがない場合は、
独立して判定できる途中セル接続エラーもソース順に併記します。安全に判定できない場合は、
幅不明の箱より後ろの位置を推測しません。
一覧は元の順序と重複を保ち、最大16個を `U+` と大文字の16進数で示します。
残りがあれば省略した個数も表示します。
幅不明の理由が未割り当て・私用文字・非文字のいずれかと分かる場合は、その分類も診断に含めます。
未割り当て文字の直後に未定義のVS15/VS16が続く場合は、両方の理由を一つの診断に示します。
この一覧からソースの一部を推測できるため、完全な秘匿機能ではありません。
診断とSpiderCamの外部由来の文字列は、項目ごとに `[raw] "..."` または `[escaped] "..."`
で表示します。引用符とバックスラッシュは常にエスケープし、制御文字などを可視化した項目は
`[escaped]` になります。対象にはC0/C1制御文字、DEL、Unicode 18.0.0のBidi_Control、
U+2028・U+2029・U+200B・U+FEFFが含まれます。`chirp` のプログラム出力は変換しません。
POSIX環境でファイル名に不正なUTF-8バイトが含まれる場合、その各バイトを大文字の `\xNN` 形式で示し、項目を `[escaped]` とします。有効なUTF-8部分は保持します。
SpiderCamではソース内の変換対象を見つけると、標準エラーに一度だけ案内を表示します。
この安全表示はプログラム出力には適用されず、出力に端末制御文字が含まれる可能性があります。
ソースファイルの末尾に改行がなくても、有効なマップはそのまま点検・実行できます。
末尾改行がある場合も実行結果は同じです。構文が途中で終わる場合は、ファイル末尾を診断位置として報告します。
ソース行を表示する場合、ラベル・引用符・エスケープ・省略表示を含む項目全体をUTF-8バイト512バイト以内に収めます。
省略候補では、前後の文脈を表示した合計バイト数を最大化し、合計が同じなら左右の差を最小化し、それも同じなら左側の文脈を優先します。
省略した側は引用符の外に `[truncated: left]`・`[truncated: right]`・`[truncated: left,right]` を表示します。
省略が必要なソース行に非ASCII文字が含まれ、境界を安全に確定できない場合は行と目印を省略します。
位置・原因・ヒントは残り、ファイル名や診断文にソース由来の内容が含まれます。
SpiderCamのソース表示も隠さないため、秘密情報を保護する機能ではありません。
実行前の警告は標準エラーへの書き込みとflushを確認してから実行を開始します。
書き込みやflushに失敗した場合は実行を開始せず非正常終了します。
内部の終了コードは1ですが、Pythonの終了処理で再flushにも失敗すると120になる場合があります。
標準エラーが使えない場合、失敗の詳細を通知できないことがあります。
出口ラベルの `true`・`false` を隣り合う文字の入れ替えで間違えた場合は、
推測として候補を示します。前後の余分な半角スペースには、除去するヒントと
最初の余分な空白の位置を示します。いずれも自動修正はしません。
不明な命令名についても、置き換え後の箱が構文上有効な場合に限り、
`chirp`・`while`・`start`・`if`・`end`・`web` の候補を推測として示します。
候補は箱や道の実行成功を保証しません。
計算で大きくなった整数は、Pythonの整数文字列変換の桁数制限を変更せずに
`chirp` とSpiderCamで表示します。整数リテラルの34桁制限は変わりません。
出力先の文字コードで表せない文字など、`chirp` の出力に失敗した場合は
実行時エラーを通知します。失敗前の出力や、書きかけの出力は残ることがあります。
文字を正しく出力するには、出力先がその文字に対応する必要があります。
例えばCLIでは、必要に応じて `PYTHONIOENCODING=utf-8` を設定できます。
一歩送りはEnterで進行、`q`とEnter・EOF・Ctrl+Cで中断します。
SpiderCamは変数の値とソースを表示するので、ログ共有時は秘密情報に注意してください。

| 終了コード | 意味 |
|---|---|
| 0 | 点検合格、または実行の正常終了（通常モードの警告は許容） |
| 1 | 実行時エラー |
| 2 | 起動・読み込み・コンパイルエラー、または厳格設定による拒否 |
| 130 | 中断 |

## 正式リリースに向けたチェック

リポジトリは公開済みです。コードが動くことと正式な配布条件の確定を分けます。
この一覧はPython CLI v0.1準備版の確認記録です。作者以外による試用は任意の
v0.1フォローアップとして残しており、v0.2の公開条件には含めません。

- [x] 作者が小作品の範囲と既知の配置制限を許容し、試作卒業を了承
- [x] CLI v0.1の機能範囲と対象確認環境を明記
- [x] 編集可能な教材と回帰テストの固定データを分離
- [x] ローカルのクリーンコピーで、全テストと下記1〜4の導入確認を通す
- [x] 今回の準備版ZIPを展開し、全テスト・導入手順・初期教材を確認
- [x] Windows ARM・Python 3.13.9で点検・実行・一歩送り・全テスト成功（作者の報告）
- [x] Windows確認結果を含む準備版ZIPを作成し、Linuxで展開後に再検証
- [ ] （任意のv0.1フォローアップ）作者以外の人が導入し、サンプルの変更・診断・修理を試す
- [x] ソースZIP・MIT License、著作権名義Parot@A.に決定
- [x] 教材は固定データの初期状態を同梱し、故意の失敗例と警告例を区別
- [ ] GitHub用の仕様メモについて、残りの記述を確認し、将来構想の食い違いを整理する
- [ ] 公開済みのファイルと履歴について、共有してよい内容か最終確認する
- [ ] 上記確認後に、正式版のバージョン表示とリリース内容を確定する

ZIPを作り直した場合は、そのZIPを展開して再検証してください。

2026-12-03のローカル確認では、キャッシュを含めない一時コピーで131テスト成功、
カフェの厳格点検・実行・Enter18回の観察、故意の失敗例の終了コードを確認しました。
親プロセスは `-S` でsite-packagesを読み込まずに実行しました。
今回の準備版ZIPでも展開後に同じ確認と全15教材の期待結果を検証しています。
Windows ARMでの作者による確認は上の表のとおりです。未確認の環境での保証ではなく、
正式公開物の確定時にも再確認が必要です。

GitHub用コピーでは、2026-12-03に `examples/` の15教材がそれぞれ
当時の固定教材と一致することを確認しました。15教材の通常実行の終了コードと、
点検の終了コード、警告が出る2教材の点検・実行それぞれでの厳格設定による拒否も
確認しています。これは各教材の全出力や
公開物全体を改めて検証したこと、作者以外による試用、共有内容の最終確認を
意味しません。教材を編集した場合は、この確認結果を編集後の状態には適用できません。

同日、GitHub用コピーのファイル一覧とシンボリックリンクを確認し、秘密鍵の見出し、
一部のトークン形式、メールアドレス、典型的な個人ホームディレクトリのパスを
文字列検索しました。該当はありませんでしたが、すべての秘密情報や個人情報の
不存在を保証するものではありません。共有内容の最終確認は未完了です。

2026-12-04には、現在のGitHub用コピーで131件のテスト成功と、トップREADME・
仕様メモ・本README内の相対リンク31件に欠落がないことを確認しました。
このコピーには `.git` メタデータがなく、コミット履歴は含まれていないため、
履歴の確認は未実施です。これらの確認は共有内容の最終確認や公開の承認を
意味しません。

同日の再確認でも131件のテストが成功し、3つのMarkdown文書にある相対リンク31件に
欠落がないことを確認しました。編集用 `examples/` の15個の `.dso` は
当時の固定fixtureと内容が一致しています。現在は共通固定データを
`../compat-tests/materials/` に集約しています。仕様メモの後半にある位置付き診断、
接続本数、分岐・ループの代表例も現行CLIで照合しました。これは仕様メモ全体の
確認完了や共有内容の最終確認を意味しません。

2026-12-06には、現在のGitHub用作業コピーで `python -m unittest -q test_drunkspider`
を実行し、133件のテスト成功を確認しました。この追試は現在の作業コピーに対するもので、
以前の準備版ZIPやWindows環境での再検証を意味しません。

追加のCLI再確認では、固定fixture15個すべての `check`・`run` と、
それぞれの `--strict-unreachable` 付き実行を確認しました。故意に失敗する
`broken_path.dso` は点検時2、`missing_variable.dso` と `typo_variable.dso` は
点検時0・実行時1、警告を含む `comments.dso` と `unreachable.dso` は通常時0・
厳格設定時2で、READMEに記載した区分と一致しました。カフェの厳格点検は無出力で0、
実行は期待する4行を出力して0でした。

導入手順の追試では、固定カフェを一歩送りでEnter18回進めると18回の操作待ちの後に
19枚目の `finished` フレームが表示され、期待する4行を出力して終了コード0でした。
修理教材は元ファイルを変更せず一時コピーの5行目をREADMEどおり修正し、Enter2回で
「道がつながった！」を出力して終了コード0になることを確認しました。

仕様メモのGUI・Unicode編集案、モジュール、並行実行、メモリ・安全、権限の節も
現行CLIの実装範囲との区別を確認しました。これらの機能は未実装の将来構想として
案内されており、この確認範囲では追加の修正はありません。仕様メモ全体の確認完了を
意味するものではありません。

追加の仕様照合では、変数・入力と出力・制御構文・演算子・リテラル・関数・並行実行・
通信と救助・メモリと安全・飼育箱・観察記録・人間の権限に関する各節の現行CLI注記を
確認しました。確認した範囲で未実装機能は将来構想として区別されており、CLI v0.1の
範囲との新たな食い違いは見つかりませんでした。これは仕様メモ全体の校閲完了や、
未決定の構想の確定、公開の承認を意味しません。

続けて、Unicodeソース検査と表示幅、アクセシビリティ、編集プレビュー、外部変更との
保存競合、3Dレーン配置、再生記録の後半を確認しました。現行CLIの対応範囲と将来構想の
区別は記載されています。Unicode幅の分類、いくつかの操作・競合解決方法などは未決定と
明示されており、この確認では追加修正はありません。将来構想の設計確定や仕様メモ全体の
校閲完了を意味するものではありません。

追加で、2D接続の方向・空白・線の交差・`while`出口と戻り道の例外、到達不能診断、
飼育箱の候補選択とIDE設定保存、再生記録の閲覧・保存・容量整理・移行・削除の規則を
確認しました。今回の範囲でも、CLIの実装済み範囲との新たな食い違いは見つかりません
でした。未実装のGUI・記録機能を実装済みと誤認させる記述も、この範囲では確認されて
いません。仕様メモ全体の校閲完了や公開の承認を意味するものではありません。

その後の再確認では、接続条件、候補の仮選択、文字列リテラルの説明を修正し、
将来のSpiderCamの更新間隔と表示上限の境界も整理しました。上記の各確認は
食い違いがないことを保証するものではありません。

導入確認は次の順で行います。

1. `python3 -m unittest -q test_drunkspider` が成功すること。
2. 固定データのカフェを `check --strict-unreachable` と `run` で確認すること。
3. 同じ固定データを `--spidercam-step` でEnter18回進め、終了すること。
4. `../compat-tests/materials/broken_path.dso` は `check` で終了コード2、
`../compat-tests/materials/missing_variable.dso` は `run` で1になること。
5. 編集用のコピーで修理・分岐変更を試し、固定データは変更しないこと。

## v0.1正式リリースの案と残課題

以下は**正式リリース前の案**です。リポジトリは公開済みですが、
正式リリース日・配布方法・最終ZIP名は未定です。準備版ZIPは作成済みですが、
正式な配布物ではありません。

### 届けるもの

- Pythonから起動するCLI実行器と、`run`・`check`・SpiderCam。
- 四方向の道、変数、単一加算、`if`、☕を消費する`while`。
- 入門・カフェ・修理練習のサンプル、固定データと自動テスト。
- 導入・仕様上の制約を記したREADME、将来構想を含む仕様メモ、MIT License。
- 確認済み環境の範囲と、テスト結果の出所。Windowsは作者報告であり、
  記録入りZIP自体のWindows再テストは未実施です。

### v0.1準備版の残課題（v0.2の公開条件ではありません）

1. **作者以外による試用：未実施・任意のフォローアップ。** ZIPの展開と導入、カフェ実行、
   サンプルの変更、エラーを頼りにした修理を試し、分かりにくい点を確認します。
   テスターはまだ決まっていません。この試用はv0.2の公開を止める条件ではありません。
2. **正式な配布物の決定と再検証：未実施。** 初期教材を固定データから用意し、
   ライセンス・README・仕様書の相対リンクを含む内容を確認します。完成した
   ZIPそのものを展開し、テスト・CLI・故意の失敗例を再確認します。
   現在の記録入り準備版ZIPのLinux検証は実施済みですが、正式版の検証ではありません。
3. **v0.1正式リリースの判断：未決定。** 残課題を確認し、正式なバージョン表示、
   リリース内容、配布方法・日程を作者が決めます。

新しい記録入りZIPのWindows再確認は未実施です。行う場合はZIPの識別名、
WindowsとPythonのバージョン、実施した操作と結果を記録します。
成功しても、他のバージョンや環境まで保証するものではありません。

### 作者以外の人にお願いする試用手順

この手順は試用者が決まったときに、準備版ZIPと一緒に渡すためのものです。
以前作成したZIP内のREADMEには、この手順は入っていません。新しい試用用ZIPには
下記と[試用者向けの案内](../試用のお願い.md)を含めます。以前のZIPを使う場合は
案内を別途共有してください。
ZIPは作者が渡したものを使い、別の人や環境で試してもらいます。以下の
`examples/` の期待結果は、配布物に含まれる初期教材を前提とします。
この手順はまだ作者以外による試用結果ではありません。GitHub用コピーの初期教材から
作った一時コピーでは、カフェの点検・実行・一歩送り・変更と道の修理を
Linuxで確認しましたが、既存ZIPの再検証ではありません。

1. ZIPを展開し、`drunkspider-v0.1-preview/drunkspider-prototype` を
   ターミナルで開いてください。Pythonのバージョンを確認します。
   Linux/macOSでは `python3 --version`、WindowsのPython Launcherでは
   `py -3.13 --version` を使えます。Python 3.13が見つからない場合は
   利用可能なバージョンを記録して無理に続けず相談してください。
   確認済みの環境は冒頭の表を参照してください。WindowsのPython Launcherを
   使う場合、以降のすべてのコマンドで `python3` を `py -3.13` に置き換えます。
2. カフェを点検・実行します。

   ```sh
   python3 drunkspider.py check examples/cafe.dso --strict-unreachable
   python3 drunkspider.py run examples/cafe.dso
   ```

   点検は無表示、実行は `300`・`600`・`900`・`目標達成！閉店します`
   の4行を期待します。
3. `python3 drunkspider.py run examples/cafe.dso --spidercam-step` で
   一歩送りを試します。Enterを18回押すと終了します。
   途中でやめるときは `q` を入力してEnterを押します。
4. `examples/cafe.dso` を別名で保存し、`count < 3` を `count < 2`
   に変更して実行します。`300`・`600` の後に
   `目標未達。おつかれさま！` が表示されるか確認します。
   `../compat-tests/materials/` は変更しないでください。
5. わざと壊れている `examples/broken_path.dso` を別名で保存し、
   コピーを `check` します。たとえば `examples/my_broken_path.dso` に保存した
   場合は、次のコマンドを使います。

   ```sh
   python3 drunkspider.py check examples/my_broken_path.dso
   ```

   最初にエラーが出るのは、この教材では想定どおりです。エラーとソース内の
   コメントを頼りにコピーを修理し、同じパスを `run` します。

   ```sh
   python3 drunkspider.py run examples/my_broken_path.dso
   ```

   修理できると `道がつながった！` と表示されます。詰まった場所も
   大切な結果なので、無理に解決せず伝えてください。

編集したコピーをコマンドに渡すときは、`examples/cafe.dso` などを
保存したファイルのパスに置き換えてください。
任意で `python3 -m unittest -q test_drunkspider`（Windowsでは
`py -3.13 -m unittest -q test_drunkspider`）も実行できます。

#### 試用後に教えてほしいこと

- 試したZIP名、OS・アーキテクチャ・Pythonバージョン。
- 次の各項目について、成功・失敗・未実施と、期待と違ったところ。
  修理教材の最初のエラーは想定どおりなので、修理後の結果を記録してください。
  - ZIPの展開と導入
  - カフェの点検・実行
  - 一歩送り
  - カフェの変更と実行
  - 道の修理と実行
- 導入・操作・サンプル編集・エラー修理で迷ったところ、分かりやすかったところ。
- 箱と道、☕がそれぞれ何をしていると理解したか。正解を答えるテストではなく、
  説明の伝わり方を知るための質問です。分からなかった場合もそのまま教えてください。
- 失敗時は実行したコマンドとエラーメッセージ。共有前にユーザー名、
  パス、ソース内容、変数値などの秘密情報がないか確認してください。

個人情報やログの共有は任意です。実行できた／できなかったという報告だけでも
役立ちます。試用結果を受け取るまで、作者以外による試用は未実施のままです。

#### お願いメッセージのひな形

試用をお願いする際は、使うZIPの名前を記入してください。以前作成したZIPには
上の試用手順と下の返信用ひな形が入っていないため、別途添えてください。
送る前に作者が共有してよい内容を確認してください。

```text
こんにちは！ 🕷️☕
作っている実験言語 DrunkSpider on Coffee のCLI準備版を、
よかったら試してもらえませんか？

これは正式リリースではありません。ZIP（名前：＿＿＿＿）を展開して、
添えた試用手順に沿ってカフェの実行や道の修理を試してもらえると嬉しいです。
途中でやめても大丈夫です。迷った場所や動かなかった場所も大切な結果です。

返信用のひな形は任意です。実行できた／できなかっただけでも助かります。
ログなどを送る場合は、ユーザー名・パス・秘密情報が含まれないか確認してください。
ありがとうございます！
```

#### 返信用のひな形

```text
試したZIP名：
OS・アーキテクチャ・Pythonバージョン（分かる範囲で）：

各項目：成功／失敗／未実施
- ZIPの展開と導入：
- カフェの点検・実行：
- 一歩送り：
- カフェの変更と実行：
- 道の修理と実行（最初のエラーは想定どおり）：

迷ったところ・分かりやすかったところ：
箱・道・☕がそれぞれ何をしていると思ったか（任意）：
期待と違った結果やエラー（共有できる範囲で）：
```

### 既知の制約（v0.1では明記し、機能追加は後で検討）

- Unicode表示幅を使ったマス目座標ではなく、診断位置はコードポイント位置。
  非ASCII箱文字以降の縦・線接続は、列を推測せずエラーにする場合があります。
- `if`の枝から通常箱や`end`への合流は未対応。`while`入力は最大2本まで。
- 計算は単一加算のみ。減算・乗算・複合式、文字列変数・連結は未対応。
- `check`は実行しないため、実行経路上の未定義変数や☕切れは検出しません。
- GUI飼育箱・入力・関数・並行処理・観察履歴は未対応。
  Python開発ソースの実験オプションで使える関数・文字列入力は、下記の別枠です。
  SpiderCamは箱単位のCLI観察で、道上アニメーションではありません。
- 開発ソースでは、行頭の `weave`・`publish`・`function` 宣言をキーワード位置付きの未対応エラーとして拒否します。
  禁止文字検査後、☕宣言やマップ解析より先に検査し、`check`・`map`・`run` は終了コード2で停止します。
  コメントや箱内文字列は対象外です。依存ファイルは読み込まず、略語 `wb`・`pb` も読み替えません。
- 位置付き診断は全エラーで統一されておらず、☕は実行時間やメモリの上限ではありません。

### 開発用：`each` ループ

Python版・Rust実験版の `--experimental-functions` では `[each item in items]` でリストを先頭から反復できます。対象式は最初の入場時に一度だけ評価し、リスト以外なら☕を消費する前に実行時エラーにします。リストの要素と順序を浅くスナップショットし、各要素の本体へ入る直前に☕を1杯消費します。空リストと最終要素の後の終了経路は☕を消費しません。ループ変数は本体内で読み取り専用で、同名の共有変数を隠し、終了後は共有変数へ戻ります。これは開発用の実験機能であり、公開CLIの対応範囲には含みません。

```sh
python3 drunkspider.py run examples/each_loop.dso --experimental-functions
cargo run --manifest-path ../drunkspider-rust-experiment/Cargo.toml -- run examples/each_loop.dso --experimental-functions
```

### 開発用：ループ制御移動

Python版・Rust実験版では `[break]` と `[continue]` を制御移動として使えます。どちらも通常の矢印で出口を描かず、最も内側の実行中ループを対象にします。`break` は条件を再評価せずそのループの `[false]` 出口へ進み、`continue` は `while` の条件再評価、`for` の更新後の条件判定、または `each` の次要素へ進みます。制御移動自体は☕を消費せず、次の本体へ入る場合は通常どおり☕を消費します。ループ外で使うとコンパイル時エラーです。

```sh
python3 drunkspider.py run examples/loop_break.dso
python3 drunkspider.py run examples/loop_continue.dso
cargo run --manifest-path ../drunkspider-rust-experiment/Cargo.toml -- run examples/loop_break.dso
cargo run --manifest-path ../drunkspider-rust-experiment/Cargo.toml -- run examples/loop_continue.dso
```

### 開発用：同一ファイルの同期関数

開発ソースでは `--experimental-functions` を使い、同期関数を試せます。Python版・Rust実験版は、数値・文字列・真偽値の関数、既定値、比較、論理条件、共有・ローカルスコープなどを段階的に実装しています。関数呼び出しは引数・既定値だけでなく、代入・`chirp`・returnのスカラー値式と値返し組み込み関数の引数にも埋め込めます。Python版との完全互換ではなく、実験機能のため公開版の対応保証にも含みません。Rust版の現在の範囲と制限は [Rust実験版のREADME](../drunkspider-rust-experiment/README.md) を参照してください。

```sh
python3 drunkspider.py check examples/functions.dso --experimental-functions
python3 drunkspider.py map examples/functions.dso --experimental-functions
python3 drunkspider.py run examples/functions.dso --experimental-functions
python3 drunkspider.py run examples/functions.dso --experimental-functions --spidercam-step
python3 drunkspider.py run examples/shared_function_values.dso --experimental-functions
python3 drunkspider.py run examples/local_functions.dso --experimental-functions
python3 drunkspider.py run examples/function_workflow.dso --experimental-functions
python3 drunkspider.py run examples/function_value_expressions.dso --experimental-functions
python3 drunkspider.py run examples/string_function_values.dso --experimental-functions
python3 drunkspider.py run examples/boolean_function_conditions.dso --experimental-functions
python3 drunkspider.py run examples/boolean_function_negated_chirp.dso --experimental-functions
python3 drunkspider.py run examples/function_comparison_conditions.dso --experimental-functions
python3 drunkspider.py run examples/function_comparison_assignment.dso --experimental-functions
python3 drunkspider.py run examples/boolean_function_comparison_return.dso --experimental-functions
python3 drunkspider.py run examples/function_comparison_return.dso --experimental-functions
python3 drunkspider.py run examples/boolean_function_logical_return.dso --experimental-functions
python3 drunkspider.py run examples/return_function_call.dso --experimental-functions
python3 drunkspider.py run examples/automatic_local_functions.dso --experimental-functions
python3 drunkspider.py run examples/default_functions.dso --experimental-functions
```

教材は入れ子の `twice(21)` / `add(left, right)` を実行して `42` を出力します。簡単な記述例：

```text
[☕ = 0]
function add(left, right) returns
[function start]→[return left + right]

[start]→[web answer = add(20, 22)]→[chirp(answer)]→[end]
```

- `--experimental-functions` では文字列と真偽値も引数・戻り値にできます。例えば `greet("Alice, Bob")` に `"Hello, " + name + "!"` を返させたり、`echo(true)` のように真偽値を受け渡したりできます。引数・戻り値の式は整数・文字列・変数を `+` で左結合に連ねられ、複数項の加算式全体や加算項を括弧で囲めます（`echo((1 + 2 + 3))`、`echo(1 + (2 + 3))`、`[return left + (right + 1)]`）。戻り値式では値返し組み込み関数も使えます。関数呼び出しと組み込み呼び出しの引数全体も、`echo((value))` のように括弧で囲めます。`outer(inner())` のように関数呼び出しを別の関数の引数全体として渡せるほか、`total(bump() + 1, 0)` のようにその引数式の加算項へ直接呼び出しを置けます。さらに `echo(length(trim(phrase())))` のように、関数引数内の値返し組み込み関数の引数にも呼び出しを置けます。代入・`chirp`・returnの通常スカラー値式や、関数引数外の値返し組み込み関数引数にも埋め込めます（例は [function_value_expressions.dso](examples/function_value_expressions.dso)）。関数呼び出し、加算項、組み込み関数引数は左から順に一度ずつ評価します。既定値でも `bump() + 1` や `toString(bump())` のように呼び出しを使い、省略時だけ左から順に評価します。比較連鎖の比較値式にも呼び出しを埋め込めます（例は [function_comparison_expressions.dso](examples/function_comparison_expressions.dso)）。論理式では真偽値関数を直接predicateとして呼び出し、比較連鎖内の関数呼び出しと組み合わせられます（例は [function_logical_expressions.dso](examples/function_logical_expressions.dso)）。`containsText(text, word())` のように組み込みpredicate引数内にも呼び出しを置けます（例は [function_predicate_arguments.dso](examples/function_predicate_arguments.dso)）。真偽値は加算できません。引用符内のカンマは引数区切りになりません。
- [nested_function_arguments.dso](examples/nested_function_arguments.dso) は、ネストした呼び出しの結果と複数引数の左から右の評価を示します。
- 既定値には整数・文字列・真偽値を使え、`+` の連鎖や値返し組み込み呼び出しでは前の引数・共有変数を参照できます。加算項は`amount = 1 + (base + 1)`のように括弧でグループ化でき、式全体の括弧も重ねられます。ユーザー定義関数は既定値全体の直接呼び出しに加え、`bump(base) + 1` の加算項や `toString(bump(base))` の組み込み引数内にも置けます。関数呼び出しを含む項・組み込み引数も左から順に評価し、引数が省略された場合だけ既定値を実行します。呼び出し先・個数・戻り値の有無はコンパイル時に検査し、値の型は評価時に検査します。先に確定した引数と共有値を呼び出し引数に使えます。連鎖加算の各項は整数または文字列です。例は [builtin_function_defaults.dso](examples/builtin_function_defaults.dso) と [function_call_defaults.dso](examples/function_call_defaults.dso) を参照してください。
- `returns` 関数では、完全なreturn値式を外側の括弧で囲めます（例：`[return ((value))]`、`[return (toNumber(value))]`）。括弧は式全体を囲む場合に限り、重ねて使えます。
- 戻り値のある関数は `[chirp(greet("Alice"))]` のように直接出力できます。直接呼び出し全体は `[chirp((greet("Alice")))]` や `[answer = (greet("Alice"))]` のように括弧で囲め、条件でも `[if((ready()))]` と書けます。関数内の `[return relay(value)]` と `[return (relay(value))]`、真偽値結果を否定する `[return !ready()]` / `[return !(ready())]` のような直接return呼び出しも使えます。否定対象が真偽値でない場合は実行時エラーです。比較連鎖の比較値式にもユーザー関数呼び出しを置けます。論理式のオペランドとして真偽値関数を使え、比較連鎖内の呼び出しと組み合わせられます。組み込みpredicate引数内にも関数呼び出しを置け、引数は左から順に評価されます。通常スカラー値式、別の関数の引数全体・加算項・引数内の値返し組み込み引数、既定値、関数引数外の値返し組み込み引数でも呼び出しを利用できます。
- [string_function_values.dso](examples/string_function_values.dso) は、カンマを含む文字列を `greet` に渡し、前の引数を参照する文字列既定値と連結を使います。その値を `relay` のローカル変数経由で返します。
- [boolean_function_values.dso](examples/boolean_function_values.dso) は、真偽値の引数・戻り値・既定値を直接 `chirp` へ渡して出力します。
- 真偽値を返す関数は `[if(ready())]` / `[while(ready())]` の条件として直接呼び出せます。`[if(!ready())]` のように結果を否定でき、`[if((ready()))]` や `[if(!((ready())))]` のように呼び出し全体を括弧で囲む形式にも対応します。引数・関数名・戻り値の有無は実行前に検査し、戻り値が真偽値でない場合は実行時エラーになります。`while` の真分岐では通常どおり☕を1つ消費します。例は [boolean_function_conditions.dso](examples/boolean_function_conditions.dso) を参照してください。
- 真偽値関数の否定結果は `[flag = !ready()]` のように変数へ代入したり、`[chirp(!ready())]` で直接表示したりできます。ローカル・共有代入の規則を保ち、戻り値が真偽値でない場合は実行時エラーです。[boolean_function_negated_chirp.dso](examples/boolean_function_negated_chirp.dso) は `false`・`true` を出力します。
- 比較条件では、比較値そのものの呼び出しに加え、比較値式内にも関数呼び出しを埋め込めます（例：`[if(0 < score() + 1 < 5)]`、`[if(minimum < length(toString(score())) < maximum)]`）。比較値と式内の呼び出しは左から順に一度ずつ評価し、比較が偽になった後の値・呼び出しは評価しません。呼び出し全体と比較全体の括弧、関数名・引数検査、比較の値型・演算規則を維持します。同じ比較連鎖は条件・代入・`chirp(...)`・関数のreturnで使えます。例は [function_comparison_expressions.dso](examples/function_comparison_expressions.dso) を参照してください。
- 比較結果も `[matched = (score()) > 3]` や `[matched = ((score() > 3))]` のように変数へ代入できます。`[matched = !((score() > 3))]` のような比較全体の否定も使えます。代入先は通常の共有・ローカル規則に従い、右辺で関数を呼び出す場合も比較の左辺を先に評価します。例は [function_comparison_assignment.dso](examples/function_comparison_assignment.dso) を参照してください。
- 同じ比較結果は `[chirp((score()) > 3)]`、`[chirp((score() > 3))]`、`[chirp(0 < score() < 5)]` のように直接表示できます。比較値は左から右へ一度ずつ評価し、比較が偽なら後続値を短絡します。比較値の型検査と、比較全体・呼び出し全体の括弧に対応します。
- `returns` 関数は `[return value > limit]`、`[return ((value > limit))]`、`[return 0 < score() + 1 < 5]` のように比較結果を返せます。比較値式内の呼び出しも左から右へ評価し、比較が偽なら後続の比較値・呼び出しを短絡します。値返し組み込み関数や括弧付き加算式も比較値に使えます。例は [function_comparison_expressions.dso](examples/function_comparison_expressions.dso) を参照してください。
- `returns` 関数は `[return (value >= low) && (value <= high)]` のような複合論理式、`[return !value]` や `[return !containsText(text, "coffee")]` のような真偽値の否定も返せます。`&&` / `||` の短絡評価と真偽値チェックを維持します。論理式内にユーザー定義関数呼び出しを埋め込む形式は未対応です。例は [boolean_function_logical_return.dso](examples/boolean_function_logical_return.dso) を参照してください。
- `[return relay(value)]` のように別の戻り値関数を直接呼び、その結果を返せます。真偽値関数には `[return !ready()]` と `[return !(ready())]` の否定も使えます。呼び出し先・引数個数・戻り値の有無はコンパイル時に検証し、否定対象の型は実行時に検査します。既存の呼び出しスタックと深度上限を適用します。例は [return_function_call.dso](examples/return_function_call.dso) を参照してください。
- 関数定義は☕宣言の後、メインマップの前に置きます。各関数のマップは独立し、入口は `[function start]` です。メインマップの最初の行は `[start]` の箱から始めてください。関数とメインの境界より前にメイン用の線だけを配置する形式は扱いません。
- 定義順に関係なく呼び出せます。引数の個数・関数名・戻り値の有無は実行前に検査し、未使用関数も検査します。引数と戻り値には整数・文字列・真偽値・リストを使えます。複数の `+` は整数加算または文字列連結として左結合で評価し、真偽値は加算できません。
- `function add(n, amount = 1)` のような数値、または `function greet(name, message = "Hello, " + name + "!")` のような文字列の既定値を末尾の引数に設定できます。省略した引数だけを呼び出しごとに左から評価し、前に確定した引数・共有変数・`+` の連鎖を使えます。既定値全体の直接呼び出し、加算項内の呼び出し、値返し組み込み関数の引数内の呼び出しに対応します。裸の名前は前の引数を優先し、`web name` は共有値を明示します。現在・後続の引数への裸の参照はコンパイルエラーですが、同名の共有値への `web name` 参照は許可します。
- 既定値は呼び出し元の引数・ローカルや、呼び出し先のローカルを参照しません。関数呼び出しを含む既定値も省略時だけ評価し、明示指定ならその式を実行しません。評価失敗時は宣言行の既定値位置と引数名を表示して、関数本体の開始前に停止します。SpiderCamの関数入口では引数が確定済みで、既定値用の一歩送りは追加しません。`default_functions.dso` は省略・明示指定・共有値の変更を試して `21`・`42`・`21`・`41` を出力します。
- 数値・文字列・真偽値の引数は呼び出しごとに独立し、同名の共有変数を隠します。通常代入は引数を更新し、`web` / `🕸` 付きの代入は共有変数を更新します。明示的な共有変数代入の右辺では、代入先と同名の裸の識別子も共有変数を読み、他の名前は通常の名前解決に従います。戻り値代入に使う関数の引数式でも同じ規則です。
- `web name` は引数に隠された共有変数を明示的に読みます。代入の右辺・比較の両辺・`chirp`・関数引数・return式で利用でき、`+` の連鎖にも使えます。共有変数が未初期化なら、同名の引数があっても実行時エラーです。`shared_function_values.dso` は引数20と共有値10を読み分け、共有値だけを11へ更新して `20`・`10`・`11`・`11` を順に出力します。
- `[local temp = expression]` と `[local answer = function(...)]` でローカル変数を宣言できます。式による宣言は整数・真偽値・文字列・リストを保存でき、関数の引数・戻り値・既定値も同じ型を使えます。メインと関数の各呼び出しで独立し、入れ子呼び出しから戻ると呼び出し元の値へ復帰します。`local_functions.dso` は `2`・`11`・共有値の `100` を出力します。
- ローカル名は、初期化箱が到達不能でも、そのマップ全体で同名の共有変数を隠します。初期化前の通常代入はローカル値を設定できますが、未設定のまま読むとエラーです。`web name` なら共有値を読み書きできます。同じローカル名の複数宣言や、引数・予約語との衝突はコンパイルエラーです。
- ローカルの初期値式で宣言先と同名の名前を読む場合、既にあるローカル値を使い、まだなければ同名の共有値を使います。両方なければ初期値評価中の読み取りとしてエラーを表示します。ループで同じ初期化箱へ戻ると再評価します。初期値式・呼び出しが成功するまで代入を完了しません。
- 共有変数名は、メインで明示 `local` に束縛されない通常の代入先・入力先と、全マップで `web` / `🕸` を付けた代入先・`web` を付けた入力先・`web name` の参照先から、実行前に収集します。戻り値の代入先や、未使用関数・到達不能箱も対象です。コメント・文字列・読むだけの裸の名前は収集しません。
- 関数内で引数・明示ローカル・共有変数名のいずれにも当たらない通常の代入先・入力先は、自動ローカルになります。戻り値の代入先も含み、各呼び出しで独立します。初回代入・入力の受け取り前に読むとエラーになり、自己参照の初回代入にも共有値へのフォールバックはありません。明示 `local` のある名前への通常代入は、そのローカルを更新します。`automatic_local_functions.dso` は入れ子と繰り返し呼び出しで `32`・`5`・メインのローカル値 `100` を出力します。
- `returns` 関数は `[return expression]` で値を返します。値なしの関数は `[return]` または `[end]` で復帰します。戻り値の受け取りは代入箱で行い、呼び出し箱の出口へ進みます。戻り値を受け取らず破棄しても構いません。
- 呼び出し自体は☕を消費しません。再帰を含む同時呼び出し256回まで許可し、257回目は実行時エラーになります。これは実行時間・メモリの隔離を保証する機能ではありません。
- `map` は各関数を別表示します。SpiderCamは関数名・元ファイルの位置・引数を含む変数を示し、関数入口とreturn箱でも一歩送りできます。関数内の `[end]` は追加入力なしで復帰し、`finished` はメインの正常終了時だけ表示します。関数内の到達不能箱も厳格検査の対象です。
- `weave` / `publish` と並行処理は未対応です。リストリテラルは通常モードでは未対応で、`--experimental-functions` では空リスト `[]`、入れ子、任意の値式を含む `[value, ...]` を使えます。リスト要素は左から評価し、末尾カンマは許可しません。比較連鎖の比較値式、論理式の真偽値オペランドと組み込みpredicate引数内の関数呼び出し、既定値の全体・加算式・値返し組み込み関数式内への埋め込みにも対応します。代入先として収集されない関数内の読み取り専用の名前は、共有変数として読みます。`local` と `web name` 式も実験オプションが必要で、オプションなしの動作は変えません。

### 開発用：プログラムへの文字列入力

Pythonの `--experimental-functions` では `[eat 🪰 as food]` または `[eat fly as food]` を使えます。
`fly` は小文字のみの予約語で、変数名・関数名・入力先には使えません。
`input`・`done` の出口をそれぞれ1本、別の辺から接続してください。
通常は標準入力の1行を文字列として受け取り、改行を除いて `food` に保存して `input` 側へ進みます。
空行は空文字列の入力であり、EOFとは区別します。改行なしの最終行も受け取ります。
EOFは `done` 側へ進み、受け取り先を作成・更新しません。EOF後の再入力も待たずに `done` へ進みます。

```sh
python3 drunkspider.py run examples/input_functions.dso --experimental-functions \
  --input-file examples/input_food.txt
python3 drunkspider.py run examples/input_functions.dso --experimental-functions \
  --input-file examples/input_food.txt --spidercam-step
```

`input_functions.dso` は同じ入力元を3回読み、教材の2行を渡すと
`first fly`・`1`・`second fly`・`1`・`done`・`0` を順に出力します。
ファイル指定なしなら、端末入力やパイプから同じように読めます。

- `--input-file` は `run --experimental-functions` 専用で、UTF-8として読みます。読み込み失敗は明示的に報告し、空入力として代用しません。`check`・`map` はプログラム入力を読みません。
- 入力箱を含むプログラムと `--spidercam-step` を併用する場合、操作用の標準入力と混ざらないよう `--input-file` が必須です。指定がなければ実行前にエラーにします。自動表示の `--spidercam` にはこの制約はありません。
- 入力先は通常代入と同じく、引数・明示ローカル・自動ローカル・共有変数へ解決します。`[eat 🪰 as web food]` または `[eat fly as web food]` で共有変数を明示できます。メインの通常入力先と全マップの明示共有入力先も、共有変数名の収集に含めます。
- 受け取った文字列は通常代入でコピーでき、`chirp(food)` で出力できます。SpiderCamでは制御文字を安全表示しますが、プログラム出力はそのままです。整数への明示変換・文字列どうしの連結・if/whileでの比較・実験関数への文字列引数や文字列戻り値は下記の実験で使えます。文字列のまま数値を要求する処理へ渡すと位置付きエラーになります。
- 入力箱も既存の座標規則に従います。教材は🪰より前の位置に左・下の出口を接続し、既定のlegacyモードで動きます。🪰の右側の線を使う配置は、外部Unicodeデータ等を準備した既存の `--coordinate-mode display` が必要です。端末の表示幅との一致は保証しません。
- 並行クモへの入力配分、中断時の待ち行列、小数・指数表記への変換は未対応です。通常モード・Rust版・配布版の対応保証には含めません。

### 開発用：整数への明示変換

Pythonの `--experimental-functions` では `[number = toNumber(food)]` と
`[valid = canConvertToNumber(food)]` を使えます。引数は1つで、整数値・変数・
加算式・文字列リテラルを指定できます。戻り値は通常の代入先ルールに従い、
`local` と `web` / `🕸` の指定も使えます。ユーザー定義関数呼び出しは引数に使えません。

- 整数値の変換は同じ値を返します。文字列は全体を判定し、ASCII数字、任意の先頭符号 `+` / `-`、符号を除いて最大34桁の整数表記だけを受け付けます。`0`・`+0`・`-0` はすべて整数の `0` です。
- 先頭ゼロの複数表記、前後の空白、空文字列、Unicode数字、桁区切り、小数、指数表記は拒否します。末尾ゼロにより正確に表せる値でも、文字列の数字列が35桁以上ならこの実験では拒否します。将来仕様の十進34桁精度による一般の変換とは別の制限です。
- `canConvertToNumber` は同じ変換規則で `true` / `false` を返し、真偽値を渡した場合は `false` です。`toNumber` の失敗は箱の位置と対応形式を示す実行時エラーで、代入や次の箱へは進みません。
- 真偽値は `true` / `false` として保存・コピー・chirp・SpiderCam表示できます。`[if(valid)]` や `[if(canConvertToNumber(food))]` で分岐でき、`while` でも使えます。`while` の真側は従来どおり☕を消費します。
- 真偽値はユーザー定義関数の引数・戻り値・既定値に渡せますが、数値として加算・順序比較することはできません。真偽値の `==` / `!=` は下記の比較実験、単一値への `!` はNOT実験、複数条件の組み合わせはAND/OR実験で扱います。比較値には複数の加算式を使えますが、比較値の式内にユーザー定義関数呼び出しを埋め込む形式は未対応です。既定値の加算式・組み込み関数式内にも関数呼び出しを埋め込めますが、小数・指数表記の変換は未対応です。

```sh
python3 drunkspider.py run examples/input_numbers.dso --experimental-functions \
  --input-file examples/input_number.txt
python3 drunkspider.py run examples/input_numbers.dso --experimental-functions \
  --input-file examples/input_number.txt --spidercam-step
```

`input_numbers.dso` は入力を確認してから変換し、教材の `41` は整数の `41` として出力します。
`-12` も変換でき、不正な入力は `not integer`、EOFは `done` と表示します。
通常モード・Rust版の対応範囲は変えません。

### 開発用：文字列への明示変換

Pythonの `--experimental-functions` では `[text = toString(value)]` を使えます。
引数は1つの整数値・真偽値・文字列で、変数・加算式・文字列リテラルを指定できます。
整数は通常表記、真偽値は `true` / `false`、文字列はその内容を返します。
`toString` 自体は出力も末尾の改行の追加も行わず、保存した値を `chirp(text)` で出力できます。

```sh
python3 drunkspider.py run examples/string_conversion.dso --experimental-functions
python3 drunkspider.py run examples/string_conversion.dso --experimental-functions --spidercam-step
```

`string_conversion.dso` は関数内の自動ローカルとメインの明示ローカルへ文字列を保存し、
`42`・`true`・`42`・`false` を順に出力します。

- 返す文字列の上限は固定の10,000 Unicodeコードポイントです。ちょうど上限ならそのまま返し、超えた場合だけ先頭9,999コードポイントと `…` を返します。省略記号も上限に含みます。UTF-8バイト数や画面上の文字幅では数えず、書記素クラスタを分割しない保証はありません。
- 入力文字列は変更せず、上限を超える入力全体をコピーしてから省略することもしません。整数・真偽値の表記は既存のchirp・SpiderCamと共有します。変換後の文字列を再び `toString` に渡しても、省略記号を重ねません。
- `local`・引数・自動ローカル・`web` / `🕸` への代入先ルールは既存の変換と同じです。変換先も共有名・自動ローカルの収集対象とし、リテラル内の `web` は共有名として読み替えません。
- `"42"` は数値の `42` とは別の型です。数値として使う場合は `toNumber` で再変換してください。文字列を真偽値や数値へ暗黙変換しません。
- 小数・指数表記の数値型、上限の設定変更は未対応です。この上限は `toString` にだけ適用し、既存のchirpの出力やプログラム入力の長さは変更しません。リストリテラルは `--experimental-functions` に限って利用できます。

### 開発用：文字列の保存と連結

Pythonの `--experimental-functions` では `[text = "coffee"]` のような文字列リテラルの
代入と、複数の `+` をつないだ加算式を使えます。各 `+` の片側には値を返す組み込みも使えます。
代入・`chirp`・値を返す組み込みの引数で同じ式を使い、`canConvertToNumber` を
直接使うif/while条件にも対応します。

```text
[☕ = 0]
[start]→[text = toString(42)]→[message = "score: " + text]→[chirp(message)]→[end]
```

- `+` は整数どうしなら従来の数値加算、文字列どうしなら連結です。複数の `+` は左から順に評価します。文字列と整数・真偽値を混ぜた加算は、代入前に箱の位置付きエラーになります。必要な変換は `toString` / `toNumber` で明示してください。
- リテラル内の `+` は文字です。`"a+b" + "+c"` は `a+b+c` になります。既存の引用符・バックスラッシュ・改行・Unicodeのエスケープを両辺で検査・復元します。
- `[chirp("score: " + text)]`、`[number = toNumber("4" + "2")]`、`[shown = toString(prefix + text)]`、`[chirp("score: " + toString(42))]`、`[label = "score: " + toString(40) + "+" + toString(2)]` も使えます。複数の `+` は左結合です。組み込み呼び出しを含む加算式は代入・chirp・組み込み引数・比較値に使え、加算式全体を括弧で囲んで代入・chirpすることもできます。比較値の加算式全体は`(1 + 2 + 3) == 6`のように括弧で囲めますが、単一値だけを囲む形式は対象外です。ユーザー定義関数呼び出しは対象外です。
- 引数・明示ローカル・自動ローカル・共有変数の読み取りと代入先の規則は維持します。リテラル内の `web temp` は共有参照とせず、文字列の右側にある `web name` は明示共有参照として収集します。
- 連結結果は省略せず、元の入力も変更しません。長さによる省略は `toString` に渡したときだけ、固定10,000 Unicodeコードポイントの規則で行います。連結結果を直接 `chirp` した場合は全内容を出力します。
- ユーザー定義関数は整数・文字列・真偽値の引数・戻り値・既定値に対応します。文字列比較・連鎖比較・単一値の否定・AND/ORの連鎖は下記の実験で扱います。文字列補間、通常モード・Rust版にはこの実験を広げません。

```sh
python3 drunkspider.py run examples/string_concatenation.dso --experimental-functions
python3 drunkspider.py run examples/string_concatenation.dso --experimental-functions --spidercam-step
python3 drunkspider.py run examples/builtin_addition.dso --experimental-functions
python3 drunkspider.py run examples/addition_chain.dso --experimental-functions
```

[string_concatenation.dso](examples/string_concatenation.dso) は関数内の自動ローカルと
メインの明示ローカルを使い、`score: 42`・`coffee time`・`42` を順に出力します。
[addition_chain.dso](examples/addition_chain.dso) は括弧付き加算式の代入・`chirp`も確認でき、`score: 40+2`・`42`・`6`・`coffee` を出力します。

### 開発用：入力文字列の前後空白を取り除く

Pythonの `--experimental-functions` では `[cleaned = trim(food)]` を使えます。
引数は1つの文字列で、変数・文字列リテラル・文字列どうしの加算式に対応します。
値だけを返し、出力や改行は追加しません。代入先を省略した `[trim(food)]` も使えます。

```text
[☕ = 0]
[start]→[food = " 42 "]→[cleaned = trim(food)]→[number = toNumber(cleaned)]→[chirp(number)]→[end]
```

- 前後に連続する Unicode 18.0.0の `White_Space` 対象25文字だけを取り除きます。ASCIIの空白・タブ・改行、NBSP、全角空白などが対象です。内部の空白は変えず、空文字列や空白だけの文字列は空文字列になります。
- 対象はPython標準の空白判定や画面上の幅ではなく、[Unicodeの公式PropList](https://www.unicode.org/Public/18.0.0/ucd/PropList.txt) に合わせた固定集合です。U+001C〜U+001F、U+180E、ゼロ幅空白U+200B、BOMのU+FEFFは取り除きません。実行時のデータ取得や追加依存は不要で、言語全体のUnicode版の正式採用を決めるものではありません。
- 元の入力、内部の空白、結合文字や絵文字の並びは保持し、Unicode正規化や長さによる省略は行いません。`toString` の固定10,000コードポイント上限とは別の処理です。
- 整数・真偽値を渡すと、代入前に箱の位置付きエラーになります。文字列への変換が必要なら別の箱で `toString` を使ってください。ローカル・引数・共有変数の名前解決と代入先ルールは既存の組み込みと同じです。
- `toNumber` / `canConvertToNumber` 自体の厳密な整数判定は変えません。`" 42 "` はそのままでは変換不可で、明示的に `trim` してから変換します。空白を取り除いても空文字列や不正な整数表記は変換できません。
- `trim` は実験モードでだけ予約します。値を返す組み込みの入れ子呼び出しはサポート対象の式・引数で使えます。ユーザー定義関数呼び出しの配置範囲は上記の関数実験の制限に従います。通常モード・Rust版への拡張は未対応です。

```sh
python3 drunkspider.py run examples/input_trim.dso --experimental-functions \
  --input-file examples/input_trim.txt
python3 drunkspider.py run examples/input_trim.dso --experimental-functions \
  --input-file examples/input_trim.txt --spidercam-step
```

[input_trim.dso](examples/input_trim.dso) は入力をtrimし、変換可能か判定してから整数にします。
[input_trim.txt](examples/input_trim.txt) の全角空白付きの `42` は `42` と出力され、
不正入力や空行・空白だけの入力は `not integer`、EOFは `done` と表示します。

### 開発用：文字列の長さを数える

Pythonの `--experimental-functions` では `[count = length(text)]` を使えます。
引数は1つの文字列で、変数・文字列リテラル・文字列どうしの加算式に対応します。
0以上の整数を返し、出力や改行は追加しません。結果を捨てる `[length(text)]` も使えます。

```text
[☕ = 0]
[start]→[text = "coffee"]→[count = length(text)]→[chirp(count)]→[end]
```

- 長さはUnicodeコードポイント数です。UTF-8バイト数、UTF-16コード単位数、表示セル数、書記素クラスタ数ではありません。空文字列は0、`"あ"` や `"🕷"` は1、`"e\u{301}"` と `"🕷\u{FE0F}"` は2です。
- 空白・改行・結合文字・ゼロ幅の文字もそれぞれ数え、元の文字列を変更しません。入力の改行除去、trimの空白除去、toStringの省略は別の処理です。10,000コードポイントを超える元の入力も、その全体の長さを返します。
- 結果は通常の整数として保存・加算・数値関数の引数や戻り値・SpiderCam表示に使えます。条件に使うときは、別の箱で結果を保存してから `[if(count == 0)]` のように明示的に比較してください。整数を真偽値として暗黙変換しません。
- 整数・真偽値を引数に渡すと、代入前に箱の位置付きエラーになります。必要なら別の箱で `toString` を使ってから数えてください。引数・ローカル・共有変数の名前解決と代入先ルールは既存の組み込みと同じです。
- 組み込み名・構文解析・予約語は同じ組み込み一覧から定義します。`length` は実験モードでだけ予約し、通常モードの同名変数は変えません。
- `length` は実験モードで文字列とリストの両方を受け取ります。文字列はUnicodeコードポイント数、リストは要素数を返します。通常モードでは利用できません。組み込みの入れ子呼び出しと、組み込みをオペランドにする加算式は、比較・組み込み引数・chirpなど各実験の対応範囲で使えます。比較の左右に値を返す組み込みを使う方法は上記の比較実験を参照してください。追加依存やUnicodeデータの準備は不要です。

```sh
python3 drunkspider.py run examples/input_length.dso --experimental-functions \
  --input-file examples/input_trim.txt
python3 drunkspider.py run examples/input_length.dso --experimental-functions \
  --input-file examples/input_trim.txt --spidercam-step
```

[input_length.dso](examples/input_length.dso) は元の入力とtrim後の長さを順に出力します。
既存の [input_trim.txt](examples/input_trim.txt) を使うと `4`・`2`、
空行なら `0`・`0`、EOFなら `done` と表示します。

### 開発用：文字列に含まれるかを調べる

Pythonの `--experimental-functions` では `[found = containsText(text, part)]` を使えます。
文字列2つを受け取り、部分文字列が含まれるかを `true` / `false` で返します。
出力や改行は追加せず、結果を捨てる `[containsText(text, part)]` も使えます。

```text
[☕ = 0]
[start]→[text = "coffee"]→[found = containsText(text, "fee")]→[chirp(found)]→[end]
```

- 各引数には変数・文字列リテラル・文字列どうしの加算式を指定できます。例えば `containsText("a,b" + ",c", "," + "c")` は `true` です。引用符内のカンマは引数を分けず、エスケープは各引数で検査・復元します。
- 大小文字を区別した、コードポイント列の連続一致です。空文字列は空文字列自身を含むどの文字列にも含まれます。Unicode正規化、書記素クラスタ単位の検索、ワイルドカードや正規表現の検索は行いません。
- 元の文字列を変更せず、長い入力も全体を検索します。toStringで省略した値を渡す場合は、その省略後の文字列だけを検索します。
- `[if(containsText(text, part))]` / `[while(containsText(text, part))]` に直接使え、保存した真偽値でも分岐できます。whileの真側は従来どおり☕を消費します。
- 引数は左から評価・型検査し、整数や真偽値は暗黙変換しません。失敗は箱の位置付きエラーで、代入や分岐先へ進みません。必要なら別の箱で `toString` を使ってください。
- 引数・ローカル・共有変数の名前解決と代入先ルールを両引数に適用します。文字列内の `web name` は共有参照とせず、両引数の実際の明示共有参照を収集します。
- 組み込みの必要引数個数を一覧で検査し、既存の1引数組み込みの規則は維持します。`containsText` は実験モードでだけ予約します。組み込みの入れ子呼び出しは値を返す組み込みの引数として比較・predicate・chirpで使えます。ユーザー定義関数呼び出しの配置範囲は上記の関数実験の制限に従います。通常モード・Rust版への拡張は未対応です。

```sh
python3 drunkspider.py run examples/input_contains.dso --experimental-functions \
  --input-file examples/input_food.txt
python3 drunkspider.py run examples/input_contains.dso --experimental-functions \
  --input-file examples/input_food.txt --spidercam-step
```

[input_contains.dso](examples/input_contains.dso) は入力に `"fly"` が含まれるかを直接ifで判定します。
既存の [input_food.txt](examples/input_food.txt) なら `fly found`、
含まれない入力や空行なら `no fly`、EOFなら `done` と表示します。

### 開発用：文字列の先頭・末尾を調べる

Pythonの `--experimental-functions` では `[found = startsWith(text, part)]` と
`[found = endsWith(text, part)]` を使えます。文字列2つを受け取り、指定した文字列で
始まる／終わるかを `true` / `false` で返します。出力や改行は追加しません。

```text
[☕ = 0]
[start]→[filename = "coffee.dso"]→[valid = endsWith(filename, ".dso")]→[chirp(valid)]→[end]
```

- 大小文字を区別したコードポイント列の一致です。空の `part` はどの文字列に対しても `true` です。空白除去・Unicode正規化・書記素クラスタ単位の比較・ワイルドカードや正規表現の検索は行いません。
- `containsText` と同じ2引数解析・型検査・スコープ規則を使います。両引数は変数・リテラル・文字列どうしの加算式に対応し、引用符内のカンマを保持します。整数や真偽値は暗黙変換せず、左から評価・型検査して箱の位置付きエラーにします。
- if/whileで直接呼び出せ、保存した真偽値でも分岐できます。whileでは文字列の更新後に再判定し、真側は☕を消費します。
- 元の入力は変更せず、長い文字列も全体を使います。toStringで省略した値を渡す場合は省略後の文字列を判定します。ファイル名に使っても、ファイルの実在や読み込みパスの安全性を検証する機能ではありません。
- 両名は実験モードでだけ予約します。組み込みの入れ子呼び出しは値を返す組み込みの引数として比較・predicate・chirpで使えます。ユーザー定義関数呼び出しの配置範囲は上記の関数実験の制限に従います。通常モード・Rust版は未対応です。

```sh
python3 drunkspider.py run examples/text_edges.dso --experimental-functions
python3 drunkspider.py run examples/text_edges.dso --experimental-functions --spidercam-step
```

[text_edges.dso](examples/text_edges.dso) は `coffee.dso` と `iced.txt` の文字列を判定し、
`true`・`true`・`false`・`false` を順に出力します。

### 開発用：文字列の一致位置を探す

Pythonの `--experimental-functions` では `[index = findText(text, part)]` と
`[index = findTextLast(text, part)]` を使えます。文字列2つから最初／最後の一致の
開始位置を0始まりのコードポイント添字で返し、見つからない場合は整数の `-1` です。
出力や改行は追加せず、結果を捨てる単独の呼び出しも使えます。

```text
[☕ = 0]
[start]→[text = "ababa"]→[first = findText(text, "aba")]→[last = findTextLast(text, "aba")]→[chirp(first)]→[chirp(last)]→[end]
```

- 上の例は `0`・`2` を出力します。重なる一致も対象にし、大小文字を区別します。空の `part` は `findText` で0、`findTextLast` で文字列の長さを返します。空文字列同士はどちらも0です。
- 添字はUTF-8バイト数・UTF-16コード単位数・表示セル数・書記素クラスタ数ではありません。結合文字や絵文字もコードポイント列のまま検索し、Unicode正規化・空白除去・正規表現の検索は行いません。
- 両引数は変数・リテラル・文字列どうしの加算式に対応し、引用符内のカンマを保持します。既存の2引数検索と同じく左から評価・型検査し、整数や真偽値は位置付きエラーになります。スコープと共有代入の右辺の規則も両引数に適用します。
- `-1` は失敗を表す正規の整数結果で、加算・数値関数の引数や戻り値・明示変換に使えます。結果を保存してから `[if(index >= 0)]` などで比較してください。`if(index)` や `if(findText(...))` のような暗黙の真偽値判定はできず、0番目の一致も「見つかった」結果です。
- 元の入力は変更せず、長い文字列も全体を検索します。toStringで省略した値を渡した場合は省略後の文字列を検索します。
- 両名は実験モードでだけ予約します。組み込みの入れ子呼び出しは比較やpredicateの値引数にも使えます。リスト検索・通常モード・Rust版への拡張は未対応です。値を返す組み込みを比較の左右に使う方法は上記の比較実験を参照してください。

```sh
python3 drunkspider.py run examples/input_find.dso --experimental-functions \
  --input-file examples/input_food.txt
python3 drunkspider.py run examples/input_find.dso --experimental-functions \
  --input-file examples/input_food.txt --spidercam-step
```

[input_find.dso](examples/input_find.dso) は入力中の `"fly"` の最初と最後の位置を出力します。
既存の [input_food.txt](examples/input_food.txt) なら `6`・`6`、
`fly and fly` なら `0`・`8`、見つからない入力や空行なら `-1`・`-1`、EOFなら `done` です。

### 開発用：文字列の一部分を取り出す

Pythonの `--experimental-functions` では `[part = substring(text, begin, finish)]` を使えます。
文字列と2つの整数添字を受け取り、開始位置を含み、終了位置を含まない部分文字列を返します。
出力や改行は追加せず、結果を捨てる単独の呼び出しも使えます。

```text
[☕ = 0]
[start]→[text = "coffee"]→[part = substring(text, 1, 4)]→[chirp(part)]→[end]
```

- 上の例は `off` を出力します。添字は0始まりのUnicodeコードポイント数で、バイト数・UTF-16コード単位数・表示幅・書記素クラスタ数ではありません。結合文字や絵文字の並びを途中で切り出せますが、正規化は行いません。
- 長さを超える開始・終了位置は文字列の長さに丸めます。開始位置が終了位置以上なら空文字列です。負の添字は位置付きエラーで、Pythonの負の添字のような末尾からの指定にはしません。
- 3引数は左から評価・型検査します。第1引数は文字列、第2・第3引数は整数のみで、真偽値や数値表記の文字列を整数へ暗黙変換しません。必要なら別の箱で `toNumber` を使ってください。型や負値の失敗時は代入や次の箱へ進みません。
- 各引数は変数・対応するリテラル・加算式に対応し、引用符内のカンマを保持します。引数・ローカル・共有変数の名前解決と共有代入の右辺の規則は、3引数すべてに適用します。
- `findText` と `length` の結果も添字に使えます。検索結果が-1の場合は切り出す前に分岐してください。元の入力は変更せず、長い切り出し結果も省略しません。toStringへ渡したときだけ既存の表示上限を適用します。
- 戻り値は文字列のままで、数値・真偽値には暗黙変換しません。`substring` は実験モードでだけ予約します。組み込みの入れ子呼び出しは比較・predicate・chirpの値引数で使えます。ユーザー定義関数呼び出しの配置範囲は上記の関数実験の制限に従います。`text[begin:finish]` のスライス構文・通常モード・Rust版は未対応です。

```sh
python3 drunkspider.py run examples/input_substring.dso --experimental-functions \
  --input-file examples/input_food.txt
python3 drunkspider.py run examples/input_substring.dso --experimental-functions \
  --input-file examples/input_food.txt --spidercam-step
```

[input_substring.dso](examples/input_substring.dso) は入力の0〜4番目と6〜8番目を取り出します。
既存の [input_food.txt](examples/input_food.txt) なら `first`・`fly`、
短い入力は末尾で丸め、空行は2つの空文字列、EOFなら `done` を出力します。

### 開発用：文字列を置き換える

Pythonの `--experimental-functions` では `[text = replace(food, old, replacement)]` を使えます。
文字列3つを受け取り、一致する部分をすべて置き換えた新しい文字列を返します。
出力や改行は追加せず、結果を捨てる単独の呼び出しも使えます。

```text
[☕ = 0]
[start]→[food = "first fly"]→[text = replace(food, "fly", "coffee")]→[chirp(text)]→[chirp(food)]→[end]
```

- 上の例は `first coffee`・`first fly` を出力します。元の文字列は変更しません。見つからなければ同じ内容を返します。大小文字を区別したコードポイント列の一致で、正規化・正規表現の検索は行いません。
- 一致は左から、重ならない範囲で置き換えます。`replace("aaa", "aa", "b")` は `ba`、`replace("aaaa", "aa", "b")` は `bb` です。置換した文字列を検索し直さないので、`replace("a", "a", "aa")` は `aa` で終わります。
- 空の `old` は位置付きエラーです。空の置換文字列は削除として使え、`replace("aba", "a", "")` は `b` です。空の入力も、oldが空でなければ空文字列を返します。
- 3引数は左から評価・型検査し、整数や真偽値は暗黙変換しません。各引数に変数・リテラル・文字列どうしの加算式を指定でき、引用符内のカンマやエスケープを保持します。失敗時は代入や次の箱へ進みません。
- 引数・ローカル・共有変数の名前解決と共有代入の右辺の規則は、3引数すべてに適用します。文字列内の `web name` は共有参照として読み替えません。
- 長く増えた結果も省略せず保持します。toStringへ渡した場合だけ既存の表示上限を適用します。結果は文字列なので、数値に使う場合は別の箱で `toNumber` を使ってください。
- `replace` は実験モードでだけ予約します。組み込みの入れ子呼び出しは比較・predicate・chirpの値引数で使えます。ユーザー定義関数呼び出しの配置範囲は上記の関数実験の制限に従います。通常モード・Rust版への拡張は未対応です。

```sh
python3 drunkspider.py run examples/input_replace.dso --experimental-functions \
  --input-file examples/input_food.txt
python3 drunkspider.py run examples/input_replace.dso --experimental-functions \
  --input-file examples/input_food.txt --spidercam-step
```

[input_replace.dso](examples/input_replace.dso) は入力中の `"fly"` を `"coffee"` に置き換え、
結果と元の入力を順に出力します。既存の [input_food.txt](examples/input_food.txt) なら
`first coffee`・`first fly`、空行は2つの空文字列、EOFなら `done` です。

### 開発用：Unicode NFCで正規化する

Pythonの `--experimental-functions` では `normalizeNFC(text)` を使えます。
Unicode 18.0.0のNFCで新しい文字列を返し、元の文字列は変更しません。

```text
[☕ = 0]
[start]→[source = "e\u{301}"]→[normalized = normalizeNFC(source)]→[chirp(normalized)]→[end]
```

この例は合成済みの `é` を出力します。互換文字の変換ではなく、NFC正規化だけを行います。
Python標準ライブラリのUnicodeデータ版には依存せず、正確なUnicode 18.0.0データを使います。
関数を使う場合だけ、プロトタイプディレクトリで依存を導入してください。

```sh
python3 -m pip install -r requirements-experimental-functions.txt
python3 drunkspider.py run examples/normalize_nfc.dso --experimental-functions
```

`normalizeNFC` は実験モードでだけ予約します。通常モードや他の組み込みの実行に、この依存は不要です。
共通例 [normalize_nfc.dso](examples/normalize_nfc.dso) は、既定の合成、Hangul合成、
結合文字の並べ替え、入力を変更しないことを示します。

### 開発用：文字列を分割・結合する

`--experimental-functions` では `split(text, separator)` が文字列リストを返し、
`join(items, separator)` が文字列要素を区切り文字列で結合します。
`split` はフラットな文字列リストを作成します。以後は添字更新、`push`、`insert`、
`removeAt` で任意の値を含むリストへ変更できます。`removeAt` は削除した値を返します。
`length` は要素数を返し、`chirp` と `toString` は
`["a", "b"]` の形式で表示します。実験モードでは `[]` や `[1, "a", [true]]` のような
空・入れ子リストリテラルも使え、要素式は左から評価します。

```text
[☕ = 0]
[start]→[items = split("a,,b,", ",")]→[chirp(items)]→[joined = join(items, "|")]→[chirp(joined)]→[end]
```

区切り文字列が空ならUnicodeコードポイントごとに分割し、`split("", "")` は空リストになります。
区切り文字列が空でなければ、連続・先頭・末尾の空要素を保持します。
空リストの `join` は空文字列を返し、区切り文字列以外の型は暗黙変換しません。

```sh
python3 drunkspider.py run examples/split_join.dso --experimental-functions
```

[split_join.dso](examples/split_join.dso) は空要素、空区切り、Unicode文字、リストの長さと表示を確認します。
空・入れ子リストや値式を含む例は
[list_literals.dso](examples/list_literals.dso) で確認できます。
通常モードは変更しません。リストは `split` または実験モード限定のリストリテラルで作成できます。`push` で末尾へ、`unshift(items, value)` で先頭へ、`insert(items, index, value)` で指定位置へ任意の値を追加できます。いずれも元の共有リストを変更し、値は返しません。`insert` の添字は0以上・リスト長以下、`removeAt(items, index)` の添字は0以上・リスト長未満の整数です。`removeAt` は削除した値を返します。`removeValue(items, value)` は `find` と同じ循環対応の構造比較で最初に一致した要素を削除し、一致しない場合は実行時エラーになります。`pop(items)` は末尾から、`shift(items)` は先頭から要素を削除して返し、空リストでは実行時エラーになります。`reverse(items)` は共有リストを直接逆順にし、`clear(items)` は全要素を削除します。どちらも値は返しません。`sort(items)` と `sortDescending(items)` は数値だけ、または文字列だけのリストを安定昇順・安定降順で並べ替えます。`find(items, value)` は先頭から、`findLast(items, value)` は末尾から探して、それぞれ最初・最後の一致添字を返します。`contains(items, value)` は同じ一致規則で要素の有無を真偽値で返します。見つからない場合、検索関数は `-1`、`contains` は `false` です。リスト要素との一致は循環にも対応した構造比較です。添字で要素を読み書きでき、`copyList` は外側だけを複製する浅いコピーです。[shared_lists.dso](examples/shared_lists.dso) は共有、各種変更、検索、浅いコピー、入れ子・循環リストを確認し、[list_literals.dso](examples/list_literals.dso) は空・入れ子・値式・関数呼び出しを含むリスト構築を確認します。さらに、[find_last.dso](examples/find_last.dso) は最後の一致検索、[contains.dso](examples/contains.dso) は有無の判定、[pop.dso](examples/pop.dso) は値返しと共有リストの削除、[shift.dso](examples/shift.dso) は先頭からの値返しと別名参照への反映、[remove_value.dso](examples/remove_value.dso) は最初の一致削除と構造比較、[reverse.dso](examples/reverse.dso) は共有リストを逆順にする動作、[clear.dso](examples/clear.dso) は全要素削除、[unshift.dso](examples/unshift.dso) は先頭追加と別名参照への反映を確認します。

`--experimental-functions` では文字列・リストに `value[start:end]` のスライスも使えます。
`start` と `end` は省略でき、範囲外は長さに丸めます。文字列はUnicodeコードポイント単位、
リストは外側だけの浅いコピーです。端点を含む式は対象の後に左から一度ずつ評価します。
負値・非整数は実行時エラーで、スライスへの代入はできません。動作例は
[slices.dso](examples/slices.dso) です。
文字列は `text[index]` でUnicodeコードポイント1つを読み取れます。
負値・非整数・範囲外は実行時エラーで、文字列への添字代入はできません。
例は [string_indexing.dso](examples/string_indexing.dso) です。

### 開発用：Unicode文字の大文字・小文字を変換する

`--experimental-functions` では `toUpper(text)` と `toLower(text)` が、
Unicodeの既定の完全な大文字・小文字変換を行います。1文字が複数文字へ展開する場合や、
小文字化が文脈に依存する場合も変換し、ロケール固有の規則や正規化は適用しません。

```text
[☕ = 0]
[start]→[chirp(toUpper("straße"))]→[chirp(toLower("ΟΣ"))]→[end]
```

共通例 [case_mapping.dso](examples/case_mapping.dso) は、`ß` と合字の展開、
ギリシャ語の語末シグマ、結合文字を含む文字列、および入力値の保持を確認します。
Python版は実行環境のUnicodeデータを使います。Rust実験版はUnicode 18.0.0の
ICU4Xデータを使うため、Unicodeデータ版によって新しい文字の結果が異なる場合があります。
通常モードは変更しません。

### 開発用：文字列とスカラー値を比較する

Pythonの `--experimental-functions` では、if/whileの条件や代入の右辺で文字列も比較できます。
比較式には変数・`web name`・文字列/整数/真偽値リテラル、または値を返す組み込み呼び出しを二つ以上並べられます。
比較式全体も括弧で囲めます。例えば `[if(food == "coffee")]`・`[while(text < "z")]`・
`[if(length(text) > 0)]`・`[matched = ((length(text) > 0))]`・`[if(0 < count <= 10)]` を使えます。

- `==` は同じ型・同じ値なら真、`!=` はその反転です。文字列はコードポイント列の完全一致で、大小文字・空白・結合文字・絵文字のVSを勝手に変更しません。
- 型が違う等値比較はエラーではなく不一致です。`"42" == 42`・`true == 1` は偽、`"42" != 42` は真です。以前の実験でエラーだった文字列と整数の等値比較も、今回からこの規則になります。
- `<` / `<=` / `>` / `>=` は、整数どうしの数値順、または文字列どうしのコードポイントの辞書順で比較します。`"10" < "2"`・`"Z" < "a"`・`"a" < "aa"` は真です。数値表記への変換・ロケールの照合・Unicode正規化は行いません。
- `a < b <= c` は `(a < b) && (b <= c)` と同じ結果です。各値は左から一度ずつ評価し、比較が偽になったら後続の値を評価しません。構文と組み込み引数は短絡する箇所も含めてコンパイル時に検証します。
- 真偽値の等値比較は使えますが、真偽値の順序比較や異種型の順序比較は位置付きエラーで停止し、どちらの枝へも進みません。未定義の名前も不一致として代用せずエラーにします。
- 比較値を左から順に評価し、中間値は次の比較に再利用します。引数・明示ローカル・自動ローカル・共有変数の名前解決を維持し、文字列内の `web name` は共有参照として収集しません。
- `length(text) > 0`・`(length(text)) > 0`・`(length(text) > 0)`・`findText(text, "fly") >= 0` のように、値を返す組み込みを比較の左右に置けます。比較値となる組み込み呼び出し全体と比較式全体の両方を括弧で囲めます。各呼び出しは左から1回ずつ評価し、引数は既存のスカラー式または入れ子の組み込み呼び出しです。ユーザー定義関数呼び出しは未対応です。
- 元の入力や長い文字列全体を比較します。`toString` によって省略した文字列は、その別の値として比較します。whileは更新後の値を再判定し、真側だけ従来どおり☕を消費します。
- 比較結果の保存・単一値の否定・複数条件の組み合わせは下記の実験で扱います。比較全体の否定はNOT実験の `!(food == "coffee")` のような形式で使えます。比較値には複数の加算式を使え、加算式全体も括弧で囲めます（例：`(1 + 2 + 3) == 6`）。リストの `==` / `!=` は内容と順序で比較し、順序比較は未対応です。文字列や整数だけを条件に書く暗黙の真偽値判定も追加しません。通常モードではリストを利用できません。

```sh
python3 drunkspider.py run examples/input_compare.dso --experimental-functions \
  --input-file examples/input_food.txt
python3 drunkspider.py run examples/input_compare.dso --experimental-functions \
  --input-file examples/input_food.txt --spidercam-step
```

[input_compare.dso](examples/input_compare.dso) は入力の `"fly"` を `"coffee"` に置き換えてから、
`"first coffee"` と一致するかを比較します。既存の [input_food.txt](examples/input_food.txt) では
`coffee ready`、一致しない入力や空行では `not coffee`、EOFでは `done` を出力します。

```sh
python3 drunkspider.py run examples/input_compare_chirp.dso --experimental-functions
```

[input_compare_chirp.dso](examples/input_compare_chirp.dso) は、文字列の等値比較結果を
`true` として直接chirpします。

```sh
python3 drunkspider.py run examples/input_compare_builtin.dso --experimental-functions
```

[input_compare_builtin.dso](examples/input_compare_builtin.dso) は括弧で囲んだ `length(...)` の結果を左右から比較し、
比較式全体を囲んだケースも含めて `true` を3回直接chirpします。比較代入・if/while・論理式・比較chirpでも同じ組み込み呼び出しを使えます。

```sh
python3 drunkspider.py run examples/input_compare_not.dso --experimental-functions
```

[input_compare_not.dso](examples/input_compare_not.dso) は比較全体をNOTで反転して直接chirpします。

```sh
python3 drunkspider.py run examples/input_compare_chain.dso --experimental-functions
```

[input_compare_chain.dso](examples/input_compare_chain.dso) は連鎖比較の短絡と後続値を評価しない動作を確認します。

```sh
python3 drunkspider.py run examples/input_compare_nested_builtin.dso --experimental-functions
```

[input_compare_nested_builtin.dso](examples/input_compare_nested_builtin.dso) は比較値を組み込み関数で入れ子にします。

```sh
python3 drunkspider.py run examples/input_compare_addition.dso --experimental-functions
```

[input_compare_addition.dso](examples/input_compare_addition.dso) は括弧付きの文字列連結・数値加算を比較値に使い、`true` を3回出力します。

```sh
python3 drunkspider.py run examples/input_compare_logic.dso --experimental-functions
```

[input_compare_logic.dso](examples/input_compare_logic.dso) はAND論理式の結果を比較値に使います。

### 開発用：組み込みの戻り値を直接表示する

Pythonの `--experimental-functions` では、値を返す組み込み呼び出しを `chirp(...)` に直接渡せます。
例えば `chirp(length(text))`・`chirp(trim(text))`・`chirp(containsText(text, "fly"))` です。
整数・文字列・真偽値を、それぞれ既存の表示形式で出力します。

- 組み込み名と引数の数・構文はコンパイル時に検査し、実行時は各組み込みと同じ型検査を行います。型違いは位置付きエラーとなり、次の箱へ進みません。
- `chirp(length(trim(text)))` のように値を返す組み込み呼び出しを入れ子にできます。比較オペランドやpredicateの引数でも使えます。また、`toString(1 == 1)` のように比較式を組み込みの引数に渡せます。連鎖比較の短絡も維持し、引数の構文は実行前に、型は実行時に検査します。ユーザー定義関数呼び出しの入れ子は未対応です。戻り値を保存してから `chirp` する既存の書き方も引き続き使えます。
- 通常モード・Rust版は変更しません。

```sh
python3 drunkspider.py run examples/input_builtin_chirp.dso --experimental-functions
python3 drunkspider.py run examples/input_builtin_nested_chirp.dso --experimental-functions
python3 drunkspider.py run examples/input_builtin_comparison.dso --experimental-functions
```

[input_builtin_chirp.dso](examples/input_builtin_chirp.dso) は整数・文字列・真偽値の組み込み結果を出力します。
[input_builtin_nested_chirp.dso](examples/input_builtin_nested_chirp.dso) は入れ子の呼び出し結果を出力します。
[input_builtin_comparison.dso](examples/input_builtin_comparison.dso) は比較結果を変換・別の組み込みの引数に渡します。

### 開発用：比較結果を保存する

Pythonの `--experimental-functions` では、比較結果を真偽値として保存できます。

```text
[☕ = 0]
[start]→[food = "coffee"]→[matched = food == "coffee"]→[chirp(matched)]→[end]
```

上の例は `true` を出力します。`[local matched = food == "coffee"]`、
`[web matched = matched == true]`、`[🕸 matched = matched == true]` も使えます。

- `==` / `!=` / `<` / `<=` / `>` / `>=` は直接のif/whileと同じ規則で比較します。値を返す組み込み呼び出しも使え、二つ以上の値をつなげられます。比較値には複数の `+` による数値加算・文字列連結や、括弧で囲んだAND/OR論理式（例：`((true) && (false)) == false`）を使えます。ユーザー定義関数呼び出しは未対応です。
- 結果は文字列や整数ではなく真偽値です。コピー・chirp・SpiderCam・toString・`if(matched)` / `while(matched)` に使えます。数値加算・toNumberには使えません。比較をユーザー定義関数の引数・returnに直接書く構文は未対応ですが、保存した結果は引数や戻り値に渡せます。
- 保存した値はその箱を実行した時点の結果です。元の文字列が変わっても自動更新しません。whileの中で `[matched = text < "b"]` を再実行すれば更新され、真側の本体へ入るときだけ☕を消費します。
- 左からの名前解決・型検査と位置付きエラーを維持し、比較が成功するまで代入しません。失敗時は以前の値を保持し、次の箱へ進みません。
- 引数・明示ローカル・自動ローカル・共有変数の代入先規則を維持します。明示共有代入の右辺の同名裸識別子は共有値を読み、明示ローカルの初期値の同名参照は既存の規則で評価します。比較の文字列内の `web name` は共有参照とせず、両辺の実際の共有参照は未使用関数でも収集します。
- 通常モード・Rust版は変更しません。比較をユーザー定義関数引数・returnへ直接書く形式は未対応です。値を返す組み込みの引数には比較式を渡せます。ユーザー定義関数は整数・文字列・真偽値の引数・戻り値・既定値に対応します。

```sh
python3 drunkspider.py run examples/input_compare_value.dso --experimental-functions \
  --input-file examples/input_food.txt
python3 drunkspider.py run examples/input_compare_value.dso --experimental-functions \
  --input-file examples/input_food.txt --spidercam-step
```

[input_compare_value.dso](examples/input_compare_value.dso) は入力が `"first fly"` と一致するかを保存し、
真偽値を表示してから分岐します。既存の [input_food.txt](examples/input_food.txt) では
`true`・`match found`、一致しない入力や空行では `false`・`no match`、EOFでは `done` を出力します。

### 開発用：真偽値を反転する

Pythonの `--experimental-functions` では、単一の真偽値またはpredicate組み込みの結果に
`!`（NOT）を使えます。

```text
[☕ = 0]
[start]→[found = false]→[missing = !found]→[chirp(missing)]→[end]
```

上の例は `true` を出力します。`[if(!found)]` / `[while(!found)]` で直接分岐でき、
`[local missing = !found]`・`[web flag = !flag]`・`[🕸 flag = !flag]` でも保存できます。

- `!true` は偽、`!false` は真です。対象は値1つで、真偽値リテラル・変数・`web name` を使えます。`! flag` / `! web flag` のような空白も許可します。
- `!containsText(text, "fly")`・`!startsWith(text, "iced ")`・`!endsWith(text, "fly")`・`!canConvertToNumber(text)` も使えます。これらのpredicate呼び出しは代入・直接のif/while・下記のAND/OR条件で利用できます。組み込みの引数は既存のスカラー式に限ります。
- 整数・文字列は暗黙変換しません。`!0`・`!""`・`!"true"` は位置付き実行時エラーです。未定義の名前もエラーで、代入や次の箱・枝へ進みません。
- 対象を1回読み取り、元の値は変更しません。保存した結果は真偽値としてコピー・chirp・SpiderCam・toString・条件へ渡せます。数値として加算・変換したり数値関数へ渡したりはできません。
- `chirp(!found)` と `chirp(!containsText(text, "fly"))` のように、否定結果を直接表示できます。さらに `toString(!found)`・`toString(!(text == "coffee"))`・`toString(!containsText(text, "fly"))` のように、真偽値を返す否定式を値返し組み込みの引数に渡せます。比較連鎖の短絡と組み込みの通常の型検査を維持します。
- 引数・明示/自動ローカル・共有変数の名前解決、共有代入右辺と明示ローカル初期値の自己参照を維持します。文字列内の `web name` は共有参照とせず、実際の参照は未使用関数でも収集します。
- `while(!flag)` は更新したflagを毎回読み直し、真側だけ☕を消費します。保存した否定結果は自動更新せず、その代入箱を再実行した場合だけ更新されます。
- `!!flag`・`!(flag)`・`!toString(text)`、否定を含む加算、ユーザー定義関数引数・returnへ直接書く形式は未対応です。比較全体は `!(text == "coffee")`、AND/OR論理式全体は `!((found) && (ready))` のように否定し、代入・if/while・AND/OR条件・chirp・値返し組み込みの引数で使えます。predicate以外の組み込み結果は別の箱へ保存してから否定してください。`(!found) && (ready)` や `(!containsText(text, "fly")) && (ready)` のような組み合わせは下記のAND/OR実験で扱います。
- 通常モード・Rust版は変更しません。`not` という名前は新しく予約せず、従来どおり識別子として使えます。

```sh
python3 drunkspider.py run examples/input_not.dso --experimental-functions \
  --input-file examples/input_food.txt
python3 drunkspider.py run examples/input_not.dso --experimental-functions \
  --input-file examples/input_food.txt --spidercam-step
python3 drunkspider.py run examples/input_builtin_not.dso --experimental-functions
```

[input_not.dso](examples/input_not.dso) は `"fly"` を含むかを判定してから、
否定した値の保存・表示と直接の否定条件を試します。
既存の [input_food.txt](examples/input_food.txt) では `false`・`fly found`、
`"fly"` を含まない入力や空行では `true`・`no fly`、EOFでは `done` を出力します。

[input_builtin_not.dso](examples/input_builtin_not.dso) はNOT結果を値返し組み込みの引数に渡します。

```sh
python3 drunkspider.py run examples/input_not_chirp.dso --experimental-functions
python3 drunkspider.py run examples/input_logic_not.dso --experimental-functions
```

[input_not_chirp.dso](examples/input_not_chirp.dso) は真偽値とpredicateの否定結果を直接chirpし、
`true` を2行出力します。

[input_logic_not.dso](examples/input_logic_not.dso) はAND/OR論理式全体の否定を代入・組み込み引数で試し、
`true`・`false` を出力します。

### 開発用：条件をAND/ORで組み合わせる

Pythonの `--experimental-functions` では、括弧で囲んだ二つ以上の条件を
`&&`（AND）または `||`（OR）で組み合わせ、保存や直接のif/whileに使えます。

```text
[☕ = 0]
[start]→[found = true]→[ready = false]→[accepted = (found) || (ready)]→[chirp(accepted)]→[end]
```

- ANDは両方が真なら真、ORはどちらかが真なら真です。上の例は `true` を出力します。`[if((found) && (ready))]` や `[while((ready) && (count < 3))]` も使えます。
- 各条件は値1つ・単一値への `!`・predicate呼び出しまたはその否定・単一の比較に対応します。真偽値を返す `canConvertToNumber`・`containsText`・`startsWith`・`endsWith` を直接呼び出せます。例えば `(containsText(food, "fly")) && (!startsWith(food, "iced "))` と書けます。関数の引数は既存のスカラー式に限り、左右の括弧は必須です。引用符内の `&&`・`||`・括弧は文字のままです。
- 左側を先に評価・真偽値検査します。ANDで左が偽、ORで左が真なら右側を読みません。`(false) && (missing)` は偽、`(true) || (missing)` は真で、右側の未初期化確認や型検査も行いません。
- 実際に評価した条件は真偽値だけを許可します。`(0) && (false)`・`(true) && (42)` は位置付きエラーです。必要な右側が未定義ならエラーで、代入や枝へ進みません。短絡で読まない右側も構文・エスケープ・共有名の収集は実行前に検査します。
- 結果は真偽値として保存・コピー・chirp・toString・条件へ渡せます。各スコープ・共有代入右辺・明示ローカル初期値の自己参照を維持し、失敗時は以前の代入値を保持します。保存値は自動更新せず、その箱を再実行すると更新します。
- whileは毎回左から再評価し、右側が必要かも毎回判定します。条件が真で本体へ入るときだけ☕を1杯消費し、論理演算自体は消費しません。
- 三つ以上も平らにつなげられ、ANDはORより優先します。`(true) || (true) && (false)` は真です。まずANDで結ばれた条件群を一つのOR候補として扱い、各群を左から評価します。群が真なら残りのOR候補を読みません。
- `(false) && (missing) || (true)` はmissingを読まず真になります。一方、`(false) && (missing) || (needed)` はneededを評価するので、未初期化ならエラーです。短絡でAND群の途中を飛ばしても、必要な次のOR候補は評価します。
- predicate組み込みも短絡された箇所では実行せず、必要になった場合だけ引数を左から評価・型検査します。短絡する箇所の構文や引数個数は実行前に検査します。
- 連鎖は再帰で深くたどらず反復で評価します。1,001条件のAND・ORを実行テストで確認していますが、これは実行時間やメモリの安全上限を保証するものではありません。
- `((a) || (b)) && (c)` のように、複数の条件をさらに括弧で囲むと優先順を変えられます。内側のORが真でも外側の `c` は必要です。各条件の括弧は省略できません。
- 比較値には複数の加算式を使えますが、加算式だけを真偽値条件として扱うことはできません。条件のpredicate以外の組み込み呼び出しやユーザー定義関数呼び出しを直接使う形式は未対応です。AND/OR論理式は `chirp(...)` から直接表示でき、`toString((true) && (false))` のように値返し組み込みの引数にも渡せます。論理式全体の否定はNOT実験の `!((true) && (false))` のように扱います。ユーザー定義関数の引数・returnへ論理式を直接書く形式は未対応です。Rust版の `--experimental-functions` はif/while条件と `chirp(...)` での直接表示に限り、括弧付き真偽値リテラル・数値比較への `!` とAND/ORをサポートしますが、真偽値変数・代入・関数引数/戻り値・predicate呼び出しは未対応です。

```sh
python3 drunkspider.py run examples/input_logic.dso --experimental-functions \
  --input-file examples/input_food.txt
python3 drunkspider.py run examples/input_logic.dso --experimental-functions \
  --input-file examples/input_food.txt --spidercam-step
```

[input_logic.dso](examples/input_logic.dso) は `"fly"` を含むか、`"coffee"` と一致する入力を受け付け、
保存したOR結果と「空でない」の比較をANDで組み合わせます。
既存の [input_food.txt](examples/input_food.txt) や `"coffee"` では `true`・`meal ready`、
それ以外や空行では `false`・`no meal`、EOFでは `done` を出力します。

```sh
python3 drunkspider.py run examples/input_builtin_logic.dso --experimental-functions
```

[input_builtin_logic.dso](examples/input_builtin_logic.dso) はAND/ORの結果を組み込み引数に渡します。

```sh
python3 drunkspider.py run examples/input_logic_chain.dso --experimental-functions \
  --input-file examples/input_food.txt
python3 drunkspider.py run examples/input_logic_chain.dso --experimental-functions \
  --input-file examples/input_food.txt --spidercam-step
```

[input_logic_chain.dso](examples/input_logic_chain.dso) は
`(found) || (food == "coffee") && (!blocked)` を試します。
`"fly"` を含む入力は左のOR候補だけで受け付け、そうでなければcoffeeとの一致とblockedの否定をANDで判定します。
blockedは入力が `"iced "` で始まるかです。blocked・accepted・分岐結果を順に表示し、
既存の [input_food.txt](examples/input_food.txt) では `false`・`true`・`meal ready`、
`"iced fly"` では `true`・`true`・`meal ready` です。
これは全体をblockedで拒否する条件ではありません。空行は `false`・`false`・`no meal`、EOFは `done` です。

[input_logic_nested.dso](examples/input_logic_nested.dso) は、このORを括弧で囲んだ例です。
`((found) || (food == "coffee")) && (!blocked)` なので、どちらの候補も `"iced "` で始まれば断ります。
次の2本を比べると、同じ `iced fly` でも `meal ready` から `no meal` に変わります。

```sh
printf 'iced fly\n' | python3 drunkspider.py run examples/input_logic_chain.dso --experimental-functions
printf 'iced fly\n' | python3 drunkspider.py run examples/input_logic_nested.dso --experimental-functions
```

```sh
python3 drunkspider.py run examples/input_logic_predicate.dso --experimental-functions \
  --input-file examples/input_food.txt
python3 drunkspider.py run examples/input_logic_predicate.dso --experimental-functions \
  --input-file examples/input_food.txt --spidercam-step
```

[input_logic_predicate.dso](examples/input_logic_predicate.dso) は、`containsText` の呼び出しを
論理条件の中で直接使う例です。`iced fly` では、foundの `true`、acceptedの `false`、
`no meal` の順に出力します。

```sh
python3 drunkspider.py run examples/input_logic_chirp.dso --experimental-functions
```

[input_logic_chirp.dso](examples/input_logic_chirp.dso) は、
二つのpredicate呼び出しを組み合わせた結果 `true` を直接chirpします。

### リリース説明のたたき台

> DrunkSpider on Coffee CLI v0.1は、箱と道で処理の流れを描く実験的な言語です。
> ☕を燃料にループし、分岐・変数・出力を使えます。CLIで事前点検し、
> SpiderCamで箱ごとの状態を観察できます。MIT LicenseのソースZIPとして提供予定です。
> Unicode座標や式・合流などに制約があり、完全な仕様実装ではありません。

試作時からの基本サンプルも実行できます。

```sh
python3 drunkspider.py run examples/hello.dso
python3 drunkspider.py run examples/hello_vertical.dso
python3 drunkspider.py run examples/hello_up.dso
python3 drunkspider.py run examples/hello_left.dso
python3 drunkspider.py run examples/hello_curved.dso
python3 drunkspider.py run examples/straight.dso
python3 drunkspider.py run examples/loop.dso
```

The first example prints `Hello, World!` followed by a newline.

## 🔧実行せずに点検：check

以下の教材の結果や後の修理手順は、`examples/` の初期状態を前提にしています。
編集後の内容は結果や行番号が変わる場合があります。固定データは変更せず、
修理や実験は教材またはそのコピーで試してください。

```sh
python3 drunkspider.py check examples/spider_care.dso
python3 drunkspider.py check examples/broken_path.dso
python3 drunkspider.py check examples/unreachable.dso --strict-unreachable
```

`check` は `run` と同じコンパイラで構文・道の接続・到達不能な箱を
点検するだけで、クモを歩かせません。`chirp` の出力・☕消費・入力待ちは
ありません。問題も警告もなければ何も表示せず、終了コード0になります。
構文・接続・ファイル読み込みのエラーは標準エラーに表示し、終了コード2です。
到達不能警告だけなら通常は0、`--strict-unreachable` を付けると2になります。

**実行成功の保証ではありません。** 未定義変数や実行中の☕切れは
検査しません。たとえば初期☕2杯の飼育入門サンプルや
[missing_variable.dso](examples/missing_variable.dso) も点検には合格します。
最後に `run` で実行時の動作を確認してください。

`--strict-unreachable` はファイル名の前後どちらでも指定できます。
`--spidercam` と `--spidercam-step` は `run` 専用で、`check` と組み合わせると
無視せず起動エラー（終了コード2）にします。

## 🕷️飼育入門：日本語ガイド付きサンプル

[spider_care.dso](examples/spider_care.dso) は、日本語コメントを読みながら
変数・曲がり道・ループ・☕消費をまとめて試せるサンプルです。
このディレクトリで実行します。

```sh
python3 drunkspider.py run examples/spider_care.dso
```

```text
0
1
2
おしごと完了！
```

初期☕は3杯。3回の本体実行で使い切りますが、次の条件がfalseなので
追加の☕を使わず、挨拶して正常終了します。
先頭だけを `[☕ = 2]` にすると、`0`・`1` の後、3回目の本体に入る前に
☕切れで失敗終了し、完了の挨拶は出ません。
このとき9行目・コードポイント位置25の `while` 箱の左端 `[` が
強調され、残量0・条件true・本体へ入る前の停止であることをヒントに表示します。
ループ条件と変数更新を確認し、必要な繰り返しなら初期☕を増やしましょう
（上限10000杯、すべてのループで共有）。`[☕ = 3]` に戻すと正常終了します。
観察モードでも同じ位置付きエラーを表示し、失敗後の `finished` はありません。

```sh
python3 drunkspider.py run examples/spider_care.dso --spidercam-step
```

観察ではEnterで一箱ずつ進めます。最初の `[start]` でも待ち、
13回のEnterで `[end]` に到着します。`q` とEnterで中断できます。
`while` の次の箱では☕が減り、加算の次の箱では `count` が増えるところを
見てみましょう。自動表示は `--spidercam`、到達不能の厳格チェックは
`--strict-unreachable` です。このサンプルには到達不能な箱はありません。

## 🔧修理練習：エラーを頼りに道を直そう

[broken_path.dso](examples/broken_path.dso) は、**わざと失敗する練習用**です。
通常のサンプルと違い、そのままでは終了コード2で停止します。

```sh
python3 drunkspider.py run examples/broken_path.dso
```

`broken path; expected a wire or source box` は「出発元へ道をたどれない」
という意味です。この例では7行目の矢印が強調され、ヒントに
`line 5, code-point offset 8` と表示されます。
矢印から逆にたどった道が、5行目の半角スペースで切れています。
コンパイルエラーなので `chirp` の出力はなく、`--spidercam-step` を付けても
Enter待ちは始まりません。

エディターの「名前を付けて保存」で `examples/repaired_path.dso` を作り、
元の練習用ファイルを残したまま、コピーの5行目だけを次のように直してください。
別の場所や名前で保存した場合は、下のコマンドもそのパスに置き換えます。

```text
修理前：[start] ─┐
修理後：[start]──┐
```

「修理前：」「修理後：」は説明用で、ソースには書きません。
**スペースを削るのではなく、`─` に置き換える**のがポイントです。
削るだけでは角が左へずれて、下の縦線とそろわなくなります。

```sh
python3 drunkspider.py run examples/repaired_path.dso --spidercam-step
```

最初は `[start]` で停止し、Enterを2回押すと挨拶して `[end]` に到着します。
標準出力は次の1行、☕は10杯のままです。

```text
道がつながった！
```

この練習では壊れた道を勝手に補修しません。線と角を見ながら直し、
再実行して確認しましょう。位置表示はまだ正式なUnicodeマス目座標ではなく、
1から数えるコードポイント位置です。

### よくあるつまずき

| 表示・症状 | 確認するところ |
|---|---|
| `wire direction does not match path` | 角の向き。`┐` と `┘` などを取り違えていないか |
| `arrow must point into a box` | 矢印の向きと、進行方向の箱。縦は隣り合う行が必要 |
| `comments must be on their own line` | 箱や道の後ろの `//` を、独立した行へ移す |
| `unreachable box` | 警告された箱まで `[start]` から道があるか。通常は警告だけ |
| `caffeine exhausted` | 強調された `while` の本体に入る☕が足りない。条件・変数更新・初期☕を確認。実行済みの出力は残る |
| `Enter: next box; q: stop` で止まる | 一歩送りの待機中。Enterで進むか、`q` とEnterで中断 |

### 🔍変数の修理練習

[missing_variable.dso](examples/missing_variable.dso) は、値を入れる前の
`count` を読むため、**実行時エラーで終了コード1になる**練習用です。

```sh
python3 drunkspider.py run examples/missing_variable.dso
```

`undefined variable: count` と表示され、5行目の `[chirp(count)]` の
左端 `[` が強調されます。コンパイルエラーとは違い、実行中にその箱へ
到着してから止まります。先に実行した `chirp` の出力は残ります。
このサンプルは最初の `chirp` で失敗するので標準出力は空です。

元の教材を残したい場合は別名で保存したコピーの5行目を次のように直し、
保存したファイルのパスを `run` に渡すと `0` と改行を出力します。

```text
[start]→[web count = 0]→[chirp(count)]→[end]
```

代入の右辺や `if`・`while` 条件で未定義の変数を読んだ場合も、その箱の位置と
ソース行、綴りと代入順を確認するヒントが表示されます。
後で通る箱や到達不能の箱に代入を書くだけでは初期化されません。
位置はコードポイント位置であり、Unicodeの表示マス幅ではありません。
SpiderCam併用時も同じエラーを表示し、失敗後に `finished` は表示しません。

### 👓変数名の打ち間違いヒント

```sh
python3 drunkspider.py run examples/typo_variable.dso
```

[typo_variable.dso](examples/typo_variable.dso) は `count` を初期化した後で
`coutn` を読み、終了コード1で停止する教材です。5行目・位置25の箱を示し、
`Did you mean: count?`（countのこと？）というヒントを表示します。
別名で保存したコピーの5行目の `chirp(coutn)` を `chirp(count)` に直し、
保存したファイルを `run` すると `0` を出力します。

候補は**その実行で既に値が入っている変数だけ**から探します。
後で代入する名前や到達不能な箱にしかない名前は候補にしません。
Python標準の `difflib.get_close_matches` を使い、大文字小文字を区別した
類似度0.8以上から最大3件を提示します。類似度の高い順、同点なら名前の
辞書順の逆順で、代入順に依存しない表示です。候補がなければ従来のヒントだけです。
短い名前などは候補が出ない場合もあり、候補が正解とは限りません。

代入右辺・`if`／`while` 条件・SpiderCamでも同じヒントを使います。
**自動補正や実行継続はしません。** `check` は実行しないので、
この教材も点検には合格します。修正後は `run` で確認してください。

## 試作卒業とv0.1への進め方

`if` 分岐と小作品「カフェ営業」を経て、作者が現在の範囲での試作卒業を了承しました。
これ以上の計算機能や合流を追加する前に、冒頭の正式リリースに向けたチェックを進めます。
リポジトリは公開済みですが、作者以外による導入確認はまだであり、安定版ではありません。

### ☕小作品：カフェ営業シミュレーション

[cafe.dso](examples/cafe.dso) は、300円の注文を3件処理し、
累計売上を表示してから `if` で900円の目標を判定する作品です。
外部からの注文入力はなく、件数・単価・目標はソース内で決めたシミュレーションです。
ここで先頭の☕は販売在庫ではなく、ループを動かす燃料です。

```sh
python3 drunkspider.py check examples/cafe.dso --strict-unreachable
python3 drunkspider.py run examples/cafe.dso
```

```text
300
600
900
目標達成！閉店します
```

3回の本体実行で☕3杯を使い切りますが、最後のfalse判定と `if` には
追加の☕が要らないため正常終了します。
`--spidercam-step` ならEnter18回・19フレームで終了し、
最後は `count=3`・`sales=900`・☕0を確認できます。

次の実験は一つずつ、元の設定に戻してから試しましょう。

| 変更 | 期待する動き |
|---|---|
| `count < 3` を `count < 2` にする | 300・600の後「目標未達。おつかれさま！」。☕は1杯残る |
| 先頭を `[☕ = 2]` にする | 300・600の後、3件目の処理前に☕切れ。閉店メッセージなし |
| 先頭を `[☕ = 0]`、条件を `count < 0` にする | 注文処理なしで「目標未達。おつかれさま！」。正常終了 |

#### 作って分かった不便さと、今回は広げなかった範囲

- 箱を長くすると戻り道の角・縦線も合わせ直す必要があります。
  制作時にも右端が1列ずれて接続検査で検出され、線と空白を直しました。
  ASCIIの経路でも配置の手間があり、将来のエディター支援の課題です。
- 数値と文字列を連結できないため、累計売上は数字だけ、結果は別の挨拶で出しました。
- 減算やリストがなくても、処理件数と足し算で同額注文の集計は作れました。
  在庫の減算や注文ごとの単価変更は、この作品の対応範囲に入れていません。
- `if` の合流はないため、成功・未達の挨拶の後にそれぞれ `end` を置きました。

この作品の制作と自動検証、作者による試作卒業の了承まで完了していますが、
正式リリースの合格判定ではありません。正式リリースに向けたチェックには
未確認項目が残っています。ここでいう作者以外による試用はv0.1準備版の任意の
フォローアップであり、v0.2の公開条件ではありません。

Run the focused tests:

```sh
python3 -m unittest -v test_drunkspider
```

回帰テストは `examples/` ではなく、共通固定データ `../compat-tests/materials/` を読みます。
練習用サンプルは自由に書き換えてかまいません。テストがサンプルを元に戻したり、
テスト開始時にその内容をコピーしたりすることはありません。
Python/Rust共通互換ランナーでは、v0.2固定の47ケースに加えて、実験的な `display` ケースと
v0.5開発用の関数互換ケースを実行します。関数ケースは両CLIを
`--experimental-functions` 付きで検査しますが、v0.2の公開範囲や関数機能の安定版昇格を意味しません。
成功時の出力と副作用に加え、添字・スライスの失敗時は終了コード、エラー分類、ソース位置を比較します。
リポジトリ同梱のUnicodeデータがある場合はそれを使い、`DRUNKSPIDER_UNICODE_DATA` があれば指定先を使います。
Unicodeデータが必要なケースは、データが見つからない場合だけスキップします。表示ケースでは、全角箱の横・縦接続、クモ絵文字の表示指定による幅の違い、
結合文字を含むクラスタ（タグ旗と通常旗にはMn・Mc・Meをそれぞれ追加し、旗の前・両方の旗順で間に置いたMn・Mc・Me、同一Mnの反復、さらにMn・Mc・Meをそれぞれ2回連続で置いたケースと3種すべてを順方向・逆方向で連続して置いたケースも検証）、地域指標記号2個ずつの旗とVS15/VS16を追加した場合の幅、および3個目が単独で残る場合の幅（幅不明として停止）、非RGIのクモZWJ列と非修飾対象への肌色修飾子の拒否、RGI通常旗・タグ旗（イングランド、スコットランド、ウェールズ）・キーキャップ・ZWJ絵文字の幅（キーキャップはVSなし・VS15で1マス、VS16で2マス）、不完全なタグ旗の拒否、肌色修飾子・ZWJの組み合わせ、©のVS15/VS16による幅の違い、幅不明・不正な表示指定の診断、および全角文字の後の診断列がコードポイント基準であることを両CLIで照合します。
飼育入門のテスト用データは初期☕3杯で固定し、2杯・0杯などの実験は
テスト内の文字列や一時ファイルで行います。

教材の初期内容や言語仕様を意図的に変更する際は、対応する固定データと
テストの期待値も確認してください。テスト成功は、編集後の `examples/` が
正常に動く保証ではありません。編集したマップ自体は `check` と `run` で確認します。

This stage accepts a leading `[☕ = integer]` declaration, an
execution map using `→`, `←`, `↓`, `↑`, and
`start`, `end`, `🕸`/`web` variable
initialization, ordinary assignment, `while`, `if`, and `chirp`.
Values are ASCII non-negative integer literals
or ASCII identifiers; after leading zeroes, integer literals have at most
34 digits. Larger exactly representable integers are not supported yet.
`chirp` also accepts string literals, including `\"`, `\\`, `\n`, `\t`,
and `\u{...}` escapes. Assigning strings to variables is not yet supported.
Assignment accepts a value or one addition of two values, such as
`[count = count + 1]`; an ordinary assignment can create a variable.
Addition uses 34 significant decimal digits with round-half-even.
Other arithmetic and compound expressions are not yet supported.
Direct vertical connections use a box, an upward or downward arrow, and a box
on consecutive lines; the arrow must align with both boxes.
`↓` travels from the upper box to the lower one, and `↑` from the lower box
to the upper one. For example, `examples/hello_up.dso` runs bottom to top:

```text
[end]
↑
[chirp("Hello, World!")]
↑
[start]
```

Upward arrows also support curved connections, `if`/`while` exits and loop return paths,
and both SpiderCam modes. They use the same gap, port, and alignment checks as
downward arrows; arrow direction is never inferred from box order.
Curved connections use `─`, `│`, `┌`, `┐`, `└`, and `┘`, with an arrow
immediately after the last wire pointing into the destination box. Wires and
corners must touch with matching ports, including at the source box; spaces
are not wires. Horizontal arrows may have spaces between themselves and boxes.
For example:

```text
[start]──┐
         │
         ↓
         [chirp("Hello, World!")]
         │
         └──→ [end]
```

Alignment is supported only when the relevant columns can be determined
from the ASCII prefix of boxes; vertical or wired connections at or after a
non-ASCII box character on the same row are rejected rather than approximated.
Direct horizontal arrows still support non-ASCII box contents.
Empty or comment lines cannot bridge gaps in paths.
The map may be separated from the declaration by empty or comment-only lines.
Compilation completes before any instruction executes. UTF-8 and a leading
UTF-8 BOM are accepted.

## Comment rows

```sh
python3 drunkspider.py run examples/comments.dso
```

A line starting with `//`, optionally preceded by ASCII spaces, is a comment
even inside the map. Its contents are not parsed as boxes, arrows, wires, or
quotes. Source-level control-character checks still apply to comments.
Comments remain visible in SpiderCam and preserve the original source line
numbers. The example prints `On the path!` and warns about the two
unreachable boxes below its internal comment. `--strict-unreachable` still
stops that example before execution.

Comment rows are **not removed or compacted** for connections. Placing one
between a box and a vertical arrow, or between two wires, breaks the path:

```text
[start]
// This row is not a wire.
↓
[end]
```

Only whole-line comments are supported. `[start]→[end] // note` is an error
at the first `/` with a hint to put the comment on a separate line.
`//` inside a quoted box string, such as `[chirp("a//b")]`, remains literal
text, not a comment. A comment before the required caffeine declaration does
not make the declaration optional or move it from the first line.

## 分岐：☕を使わないif

```sh
python3 drunkspider.py check examples/branch.dso
python3 drunkspider.py run examples/branch.dso
python3 drunkspider.py run examples/branch.dso --spidercam-step
```

[branch.dso](examples/branch.dso) は、在庫 `stock` が1なら「販売できるよ！」、
0なら「売り切れ！」と鳴くサンプルです。初期☕0杯でも動きます。
5行目の `web stock = 1` を `web stock = 0` にすると別の道を試せます。
一歩送りではどちらもEnter4回・5フレームで終了します。

`[if (条件)]` は条件を一度評価し、`[true]` または `[false]` の道だけを
実行します。条件は `while` と共通で `true`・`false` または値どうしの
単一の数値比較です。未定義変数は位置付きエラーとなり、似た変数名のヒントも使えます。
選ばなかった道は実行しませんが、構文・接続は両方とも検査します。
到達不能判定でも条件値によらず両出口をたどります。`check` は条件を評価しません。
複数条件は `[else if (条件)]` 箱でつなげられます。直前の条件箱の `[false]` 出口を
`else if` 箱へ明示的につなぎ、条件と `true` / `false` 出口は `if` と同じ規則で使います。
`[else]` は入力を唯一の出口へ通す箱で、☕を消費しません。通常箱と同じく入力・出力を
それぞれ1本つなぎます。例は [else_if.dso](examples/else_if.dso) を参照してください。

出口ラベル・stem・曲がり道の規則は `while` と同じです。
各 `if` には異なる辺の `true`／`false` 出口がそれぞれ1本必要で、
入力は最大1本です。未到達の `if` は通常警告、厳格モードでは失敗になります。
最初は枝ごとに別の `end` へ進めます。通常箱・`if`・`end` への合流は未対応です。
`while` への最大2本の入力（初回と戻り道）は既存どおり使えます。

**`if` はどちらへ進んでも☕を消費しません。** そのため閉路検査では
`while` のtrue辺だけを除き、`if` の両辺は残します。到達不能部分も含め、
☕を使わずに回れる閉路は条件値によらずコンパイルエラーです。
`if` をループ内で使う場合も、戻り道には `while` のtrue辺を通る必要があります。

## Loops and caffeine

Run `python3 drunkspider.py run examples/loop.dso` to print:

```text
0
1
2
```

The example starts with 10 cups and finishes with 7. Change its first line to
`[☕ = 2]` to see `0` and `1`, then a caffeine-exhaustion error on stderr.
The third iteration does not execute. `[☕ = 3]` is enough to finish normally:
the final false condition does not consume another cup.

`while` conditions currently accept `true`, `false`, or a single numeric
comparison (`<`, `<=`, `>`, `>=`, `==`, `!=`) between values. Numeric truthiness,
boolean variables, and compound conditions are not supported.
Each `while` has exactly one `[true]` and one `[false]` exit on different sides.
The label must touch a single `─` (horizontal) or `│` (vertical) stem touching
the `while` box. Labels contain no padding spaces. Vertical paths meet the
label's opening `[` column. After a label, wires or an arrow must touch it;
horizontal spaces remain allowed between the destination arrow and its box.
Labels are path markers, not instructions. Exits can lead to separate `[end]`
boxes; returning to `while` is optional.

Conditions are evaluated first. A true condition consumes one cup immediately
before following the true exit. With no cups left, execution fails without
entering that body, reporting the filename and the `while` box's 1-based line
and code-point offset. The source excerpt marks the opening `[` with `>>`/`<<`;
the hint explains the zero balance and suggests checking the loop condition,
updates, and initial supply. Already-written output is preserved. These located
errors also work in both SpiderCam modes; failure never produces a `finished`
frame. A false condition consumes nothing. All while/for loops in one execution
share the same remaining caffeine. Straight paths consume none.
The Python `execute` function returns remaining caffeine on successful
completion; the CLI does not add it to program output.

`while` and `for` accept at most two input paths. Ordinary boxes and `[end]` accept
at most one; ordinary boxes have one output and `[end]` has none. `[start]`
has no inputs and one output. Static cycle validation removes only `while` true exits
and `for` true exits and rejects any remaining cycle, even one unreachable from `[start]`; this
prevents endless execution without caffeine consumption.
CLI exit codes are 0 for success, 1 for runtime failure (including caffeine
exhaustion), and 2 for invalid source or invocation.

## CLI SpiderCam

```sh
python3 drunkspider.py run examples/loop.dso --spidercam
```

`--spidercam` can appear before or after the source filename (after `run`).
Without the flag, output and execution are unchanged.
With it, each executable box produces a numbered frame on stderr containing
the source map, remaining caffeine, and current variable values. The active
box is surrounded by `>>` and `<<` in the display only; source is not modified.
For example, the loop condition is highlighted as `>>[while (count < 3)]<<`.
These delimiters widen that displayed row; they are not extra map cells.

Frames show state **before** the highlighted box runs. Thus the frame at a
body box shows caffeine already consumed by `while`, and the following frame
shows any assignment's updated value. Reaching `[end]` produces a `finished`
frame. Runtime failures leave the last pre-execution frame followed by the
normal CLI error; no `finished` frame is emitted for a failed execution.
Invalid source is rejected before any observation frames or program output.
Frame numbers start at 1 for each execution. Header `line` is the 1-based
source line and `offset` is the opening bracket's 1-based **code-point** offset,
not a full Unicode display-cell coordinate.

`chirp` still writes only to stdout, so piping stdout does not mix in
observation frames. Frames are streamed immediately, without delays, terminal
clearing, ANSI control sequences, or retained replay history. The CLI creates
no observation files. Terminal scrollback or user-directed redirection may
retain displayed variable values; do not share observations containing secrets.
Observation adds output overhead and can slow execution considerably.
An observation write/encoding failure is a runtime failure, not silently ignored.

### Manual stepping

```sh
python3 drunkspider.py run examples/loop.dso --spidercam-step
```

`--spidercam-step` enables observation automatically; `--spidercam` is optional
when stepping. Either flag may appear before or after the filename (after
`run`), but repeating the same flag is an invocation error.
The map and state appear first, then execution waits before the highlighted
box runs:

- Press **Enter** to execute that one box and move to the next.
- Type **q**, then Enter, to stop without executing the highlighted box.
- Other input reports an unknown command and stays at the same box.

The initial `[start]` also waits. Reaching `[end]` displays `finished` and
exits without another prompt. Waiting does not change variables or consume
caffeine. A `while` condition and any cup consumption happen only after Enter.
Previously printed output is not rolled back when stopping.
The loop example requires 12 Enter presses to reach its final frame.

Control commands are read from stdin. Prompts and observations use stderr,
and `chirp` still uses stdout. EOF (including Ctrl+D on an empty terminal
input line), `q`, or Ctrl+C interrupts execution with a message and exit code
130, not a successful finish. Piped control input is supported, but reaching
EOF does not automatically resume execution. Control read/write errors
are runtime failures (exit code 1).

This is a box-by-box observer, not animated movement along wires.
Browser UI, timing, spider IDs, and replay are not yet implemented.
The Python API accepts optional keyword-only `observation` and `step_input`
text streams in `execute` and still returns remaining caffeine.
`step_input` requires `observation`; cancellation raises `ExecutionInterrupted`
(Ctrl+C raises `KeyboardInterrupt`), which the CLI reports as exit code 130.

## Map diagnostics

Map syntax and connection errors now include a filename, source line, and
1-based **code-point offset**, plus a source excerpt marking the problematic
character with `>>` and `<<`. For example, `[start] [end]` has no connecting
arrow, so the start box has an output error and the end box is unreachable:

```text
broken.dso:2:9: warning: unreachable box: no path from [start]
  location: line 2, column 9 (code-point offset, not display cells)
  2 | [start] >>[<<end]
  hint: Connect this box to the execution path, or remove it.
broken.dso:2:1: error: [start] requires 1 output paths; got 0
  location: line 2, column 1 (code-point offset, not display cells)
  2 | >>[<<start] [end]
  hint: Check arrow directions and connections; paths cannot branch or merge here.
```

The CLI prints warnings before errors. The missing start output still prevents execution.

The excerpt does not insert characters into the source file. Inline markers
avoid guessing terminal widths for Japanese text, combining characters, or
emoji. These offsets are **not** the specification's Unicode display-cell
coordinates. A box error points at its opening bracket, an unconnected arrow
at the arrow, and a mismatched wire port at the wire or corner. For a broken
backward trace, the arrow diagnostic also describes where tracing stopped.
Hints describe connection rules; they do not automatically repair the source.

Independent box connection-count errors are reported together, distinguishing
input from output. Unused wires are grouped only through mutually matching
ports, with one diagnostic at each component's topmost, leftmost character.
These unused-wire errors can appear alongside box errors. Malformed tokens
or unsafe path traces still stop analysis early rather than guessing further
connections and producing misleading secondary errors.
Compilation errors retain exit code 2 and never start program output or
SpiderCam prompts. Undefined-variable and caffeine-exhaustion runtime errors also use located
diagnostics, with exit code 1 and any already-written program output preserved.
Declaration, encoding, and other runtime errors still use their existing
formats; uniform diagnostics for all error types remain future work.
The Python `CompileError.diagnostics` tuple exposes located map errors as
`Diagnostic` objects with `row`, `offset`, `message`, and optional `hint`.

## Unreachable boxes

```sh
python3 drunkspider.py run examples/unreachable.dso
python3 drunkspider.py run examples/unreachable.dso --strict-unreachable
```

By default, the first command warns about each unreachable executable box on
stderr, prints only `On the path!` on stdout, and exits successfully. Unreachable
boxes are not executed, consume no caffeine, and produce no SpiderCam frames.
Zero inputs alone are not an error for an ordinary box, `if`, `while`, `for`, or `[end]`.
Other syntax and connection rules still apply everywhere: missing outputs,
extra inputs, invalid labels, and non-caffeine-consuming cycles remain errors
even in unreachable components.

Reachability follows both `if`/`while` exits regardless of the condition's value.
Labels are path markers and do not receive separate unreachable warnings.
When connections are safely known, warnings can accompany compile errors;
malformed tokens or broken traces may stop analysis before warnings are known.
Locations retain the code-point-offset limitation described above.

`--strict-unreachable` treats the presence of unreachable warnings as a reason
to stop before any execution, SpiderCam frames, or input prompts, with exit
code 2. Warnings are still printed as warnings followed by an explicit strict
mode error. With no unreachable warnings, strict mode executes normally.
With `check`, strict mode rejects unreachable warnings without executing anything.
Without warnings, `check` exits successfully and silently.
The flag works before or after the filename (after `run` or `check`); duplicate uses
are rejected. This flag controls unreachable-box warnings only, not implicit
variables or any future strict settings. TOML configuration is not implemented.

Python callers can inspect `program.execution_map.warnings` after compilation;
`execute` does not print compiler warnings itself. Compile failures expose
safe reachability warnings via `CompileError.warnings`. Each is a `Diagnostic`
with `severity="warning"`; callers decide how to display or enforce them.
For undefined-variable and caffeine-exhaustion failures, `RuntimeError_.diagnostic` provides the
located `Diagnostic`; it is `None` for runtime errors not yet using this format.
If `chirp` output fails due to an I/O or encoding error, `execute` raises `RuntimeError_`
with the original exception as its cause; earlier or partially written output may remain.

## Remaining limitations

`for (i = 1; i <= 5; i = i + 1)` is also available with `[true]` and `[false]`
exits. It consumes one cup before each true-path body entry, keeps the control
variable separate from shared variables during the loop, and restores a
same-name shared variable after the false exit. Reassigning the control
variable in the body, reusing an enclosing loop variable, or reading the loop
variable after the loop without an outer shared variable is a compile-time
error. Initializer and update clauses accept simple assignments. With
`--experimental-functions`, they also accept direct user-defined
value-returning function calls and calls within addition expressions such as
`index = next() + 1`, including calls nested in value-returning built-in
arguments such as `length(nextText())` or another user-defined call such as
`outer(inner())`, plus logical expressions such as
`flag = (true) || (false)`. Comparison assignments are also supported, with or
without user-defined function calls, such as `flag = next() == 1`. Logical
expressions may call boolean-returning functions. Calls follow short-circuit
evaluation. Logical operands require boolean return values at runtime;
comparison expressions use the normal comparison type rules. The two forms
can be combined, as in `(next() == 1) && (isEnabled())`.
See [for_loop.dso](examples/for_loop.dso) and
[for_function_calls.dso](examples/for_function_calls.dso) and
[for_initializer_function_no_caffeine.dso](examples/for_initializer_function_no_caffeine.dso) and
[for_initializer_function_before_caffeine_error.dso](examples/for_initializer_function_before_caffeine_error.dso) and
[for_break_skips_update_function.dso](examples/for_break_skips_update_function.dso) and
[for_break_restores_shared_variable.dso](examples/for_break_restores_shared_variable.dso) and
[for_nested_break_update_scope.dso](examples/for_nested_break_update_scope.dso) and
[for_nested_continue_update_scope.dso](examples/for_nested_continue_update_scope.dso) and
[for_update_function_before_caffeine_error.dso](examples/for_update_function_before_caffeine_error.dso) and
[for_builtin_arguments.dso](examples/for_builtin_arguments.dso) and
[for_nested_function_calls.dso](examples/for_nested_function_calls.dso) and
[for_function_condition.dso](examples/for_function_condition.dso) and
[for_predicate_condition.dso](examples/for_predicate_condition.dso) and
[for_comparison_condition.dso](examples/for_comparison_condition.dso) and
[for_logical_condition.dso](examples/for_logical_condition.dso) and
[for_condition_function_loop_variable_argument.dso](examples/for_condition_function_loop_variable_argument.dso) and
[for_condition_nested_function_arguments.dso](examples/for_condition_nested_function_arguments.dso) and
[for_condition_function_default_arguments.dso](examples/for_condition_function_default_arguments.dso) and
[for_condition_explicit_argument_skips_default.dso](examples/for_condition_explicit_argument_skips_default.dso) and
[for_condition_update_function_arguments.dso](examples/for_condition_update_function_arguments.dso) and
[for_logical_or_condition.dso](examples/for_logical_or_condition.dso) and
[for_mixed_logic_condition.dso](examples/for_mixed_logic_condition.dso) and
[for_negated_function_condition.dso](examples/for_negated_function_condition.dso) and
[for_false_function_condition_no_caffeine.dso](examples/for_false_function_condition_no_caffeine.dso) and
[for_true_function_condition_no_caffeine.dso](examples/for_true_function_condition_no_caffeine.dso) and
[for_non_boolean_function_condition_no_caffeine.dso](examples/for_non_boolean_function_condition_no_caffeine.dso) and
[for_logical_header.dso](examples/for_logical_header.dso) and
[for_comparison_header.dso](examples/for_comparison_header.dso) and
[for_mixed_logic_header.dso](examples/for_mixed_logic_header.dso).

Outside the documented experimental features, syntax is rejected rather than
ignored. In the default mode, `each` and string/list expressions are not
available; `each` requires `--experimental-functions`. `[break]` and
`[continue]` are available inside loops and are compile-time errors outside
them. Unicode identifiers, unlabeled branching, merging outside the supported
loop inputs, implicit-variable strict settings, graphical 2D observation, and
full Unicode 18 source validation and cell-position diagnostics are not
implemented yet. This restricted first slice does not establish full
specification compliance.
Implicit-variable warnings and their strict settings are not implemented.
The full decimal arithmetic, remaining Unicode rules, general graph validation, and
diagnostic details need implementation and tests in later stages.

## 無効なUTF-8入力

ソースファイルに無効なUTF-8が含まれる場合は、ファイル全体のバイト位置に加えて行、行内のバイト列、不正バイトを診断します。プログラムは実行せず、終了コードは2です。
