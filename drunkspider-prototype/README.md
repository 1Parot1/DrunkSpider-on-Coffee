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
外部Pythonパッケージは使っていないため、`pip install` は不要です。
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
python3 drunkspider.py run ../compat-tests/materials/cafe.dso
```

WindowsでPython Launcherを使う場合、上の `python3` を `py -3.13` に
置き換えて実行できます（Python 3.13がLauncherに登録されている場合）。
`py -3.13 --version` で使用するバージョンを確認してください。

固定データでの期待出力は `300`・`600`・`900`・`目標達成！閉店します` の4行です。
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
ドキュメント（全体仕様メモを含む）に適用します。著作権表示と許諾表示を
保持する条件で改変・再配布・商用利用を認め、無保証で提供します。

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
python3 drunkspider.py run examples/cafe.dso
python3 drunkspider.py run examples/cafe.dso --spidercam
python3 drunkspider.py run examples/cafe.dso --spidercam-step
python3 drunkspider.py check examples/cafe.dso --strict-unreachable
```

`chirp`だけが標準出力を使い、診断・警告・SpiderCamは標準エラーを使います。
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
  SpiderCamは箱単位のCLI観察で、道上アニメーションではありません。
- 位置付き診断は全エラーで統一されておらず、☕は実行時間やメモリの上限ではありません。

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
frame. A false condition consumes nothing. All whiles in one execution
share the same remaining caffeine. Straight paths consume none.
The Python `execute` function returns remaining caffeine on successful
completion; the CLI does not add it to program output.

`while` accepts at most two input paths. Ordinary boxes and `[end]` accept
at most one; ordinary boxes have one output and `[end]` has none. `[start]`
has no inputs and one output. Static cycle validation removes only `while` true exits
and rejects any remaining cycle, even one unreachable from `[start]`; this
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
Zero inputs alone are not an error for an ordinary box, `if`, `while`, or `[end]`.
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

Other syntax is rejected rather than ignored. In particular, `for`/`each`,
other expressions, string-valued variables, Unicode identifiers,
unlabeled branching, merging outside the supported `while` inputs, implicit-variable strict settings,
graphical 2D observation, and full Unicode 18 source
validation and cell-position diagnostics are not implemented yet. This
restricted first slice does not establish full specification compliance.
Implicit-variable warnings and their strict settings are not implemented.
The full decimal arithmetic, remaining Unicode rules, general graph validation, and
diagnostic details need implementation and tests in later stages.
