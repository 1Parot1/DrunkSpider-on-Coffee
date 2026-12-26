# DrunkSpider on Coffee v0.4.0 リリースノート

> **タグ付き・未公開候補：** v0.4.0タグとソース・バイナリアーカイブは作成・検証済みですが、GitHub Releaseでは未公開です。v0.3.0タグとその配布アーカイブは変更していません。

## 概要

v0.4.0候補では、Rust実験版の関数機能を数値中心の基本実装から広げ、文字列・真偽値、入力、スコープ制御、組み込み関数、論理条件、関数内SpiderCamを試せるようにしています。Python版との実験機能パリティを優先し、安定した共通互換範囲とは分けています。

## 主な変更

- Python版・Rust実験版に `[else if (condition)]` の条件分岐箱を追加しました。直前の条件箱の `[false]` 出口へ接続し、`if` と同じ条件・出口規則で複数条件を表せます。共通例 [else_if.dso](drunkspider-prototype/examples/else_if.dso) とPython/Rustパリティテストを追加しました。
- Python版・Rust実験版に `[else]` 通過箱を追加しました。入力経路を唯一の出口へ進め、☕は消費しません。共通例の最終不成立経路で動作を確認できます。
- Rust実験版の `--experimental-functions` で整数・文字列・真偽値の同期関数、既定値、再帰、値あり・値なしのreturnを扱えます。
- Python版・Rust実験版とも、既定値で値返し組み込み関数を使えます。前の引数や明示共有値を参照し、省略時だけ評価します。例は [builtin_function_defaults.dso](drunkspider-prototype/examples/builtin_function_defaults.dso) です。
- 既定値全体としての直接呼び出しに加え、加算項・値返し組み込み関数の引数内にもユーザー定義関数呼び出しを置けます。省略時だけ評価し、先行引数や共有値を使えます。呼び出し・加算項・組み込み引数は左から順に評価します。例は [function_call_defaults.dso](drunkspider-prototype/examples/function_call_defaults.dso) です。
- 既定値の共有値参照と文字列predicateを使い、関数の既定値から真偽値関数の条件分岐まで通す両CLI共通のワークフロー例を追加しました。例は [function_workflow.dso](drunkspider-prototype/examples/function_workflow.dso) です。
- 明示的な `local` / `web` と自動ローカル・共有名の解決、関数内の行入力、共有入力、関数のネスト呼び出しを追加しました。
- `toNumber` / `canConvertToNumber`、文字列検索・判定・置換・切り出し・変換・`trim`・`length` のスカラー用組み込み関数を追加しました。
- 論理条件、比較結果の代入、比較連鎖の直接比較値としての関数呼び出し、条件やreturnからの真偽値関数呼び出しに対応しました。比較値は左から右へ一度ずつ評価し、比較が偽になった後の呼び出しは短絡します。
- 比較値式にも関数呼び出しを埋め込めるようにしました（例：`0 < score() + 1 < limit`、`length(toString(score()))`）。比較連鎖の短絡と評価順を保ちます。例は [function_comparison_expressions.dso](drunkspider-prototype/examples/function_comparison_expressions.dso) を参照してください。
- `outer(inner())` のように関数呼び出しを別の関数の引数全体として渡せるようにし、各引数を左から右へ一度だけ評価します。共通例 [nested_function_arguments.dso](drunkspider-prototype/examples/nested_function_arguments.dso) で結果と評価順を確認できます。
- 関数呼び出しを別の関数の引数式内の加算項としても評価できるようにしました（例：`total(bump() + bump(), 0)`）。内側の呼び出しと加算項は左から右へ評価します。
- 関数引数内では値返し組み込み関数の引数にも関数呼び出しを置けます（例：`echo(length(trim(phrase())))`）。複数の組み込み引数や加算項にある呼び出しも左から順に評価します。
- 代入・`chirp`・returnの通常スカラー値式、および関数引数外の値返し組み込み関数引数にも関数呼び出しを埋め込めます。共有状態の更新は式内で左から順に反映します。共通例 [function_value_expressions.dso](drunkspider-prototype/examples/function_value_expressions.dso) で評価順とPython/Rustの結果を確認できます。
- 論理式のオペランドとして真偽値関数を呼び出し、比較連鎖内の関数呼び出しと組み合わせられます。`&&` / `||` の短絡と否定、条件・代入・`chirp`・returnでの評価順を維持します。共通例 [function_logical_expressions.dso](drunkspider-prototype/examples/function_logical_expressions.dso) で評価順、短絡、共有状態の更新を確認できます。
- `containsText(text, word())` のように、組み込みpredicateの引数内にも関数呼び出しを置けます。引数は左から順に評価し、論理式の短絡とコンパイル時の呼び出し検証を保ちます。例 [function_predicate_arguments.dso](drunkspider-prototype/examples/function_predicate_arguments.dso) で条件・論理式・returnを確認できます。
- Python版・Rust実験版の `--experimental-functions` に `normalizeNFC(text)` を追加しました。Unicode 18.0.0のNFCで新しい文字列を返し、元の値は変更しません。Python標準ライブラリのUnicodeデータ版に依存しない固定データを使います。共通例 [normalize_nfc.dso](drunkspider-prototype/examples/normalize_nfc.dso) は結合文字、Hangul、正規化後の長さと入力保持を確認します。
- Python版・Rust実験版の `--experimental-functions` に `split(text, separator)` と `join(items, separator)` を追加しました。空区切りではUnicodeコードポイントごとのフラットな文字列リストを返し、空の要素を保持します。リストの `length`・`chirp`・`toString` にも対応します。共通例 [split_join.dso](drunkspider-prototype/examples/split_join.dso) とPython/Rustパリティテストを追加しました。
- Python版・Rust実験版の `--experimental-functions` でリストリテラル `[]` と `[value, ...]` を追加しました。入れ子、値返し組み込み関数、ユーザー定義関数呼び出しを要素に含められ、左から順に評価します。通常モードは変更せず、末尾カンマは許可しません。共通例 [list_literals.dso](drunkspider-prototype/examples/list_literals.dso) とPython/Rustパリティテストを追加しました。
- Python版・Rust実験版の `--experimental-functions` で文字列・リストの読み取りスライス `value[start:end]` に対応しました。端点省略・範囲クランプ、Unicodeコードポイント単位の文字列切り出し、浅いリストコピーに対応し、対象と端点は左から一度ずつ評価します。通常モードは変更せず、負値・非整数とスライス代入を拒否します。共通例 [slices.dso](drunkspider-prototype/examples/slices.dso) とPython/Rustパリティテストを追加しました。
- Python版・Rust実験版の `--experimental-functions` で文字列の添字読み取り `text[index]` に対応しました。Unicodeコードポイント1つを返し、負値・非整数・範囲外は実行時エラー、文字列への添字代入は拒否します。共通例 [string_indexing.dso](drunkspider-prototype/examples/string_indexing.dso) とPython/Rustパリティテストを追加しました。
- Python版・Rust実験版の `--experimental-functions` に値返し組み込み `shift(items)` を追加しました。共有リストの先頭要素を削除して返し、空リストでは実行時エラーになります。共通例 [shift.dso](drunkspider-prototype/examples/shift.dso) で、別名参照への変更反映、異なる値型と入れ子リストを確認できます。
- Python版・Rust実験版の `--experimental-functions` に `removeValue(items, value)` を追加しました。`find` と同じ循環対応の構造比較で最初の一致要素を共有リストから削除し、一致しなければ実行時エラーになります。共通例 [remove_value.dso](drunkspider-prototype/examples/remove_value.dso) で重複値・入れ子・循環リストの動作を確認できます。
- Python版・Rust実験版の `--experimental-functions` に `reverse(items)` を追加しました。共有リストを直接逆順にし、値は返しません。共通例 [reverse.dso](drunkspider-prototype/examples/reverse.dso) で別名参照・入れ子・空リストを確認できます。
- Python版・Rust実験版の `--experimental-functions` に `clear(items)` を追加しました。共有リストの全要素をその場で削除し、値は返しません。共通例 [clear.dso](drunkspider-prototype/examples/clear.dso) で別名参照・入れ子・空リストを確認できます。
- Python版・Rust実験版の `--experimental-functions` で共有リストの添字読み書き、`push(items, value)`、先頭追加の `unshift(items, value)`、値返しの `pop(items)`、`insert(items, index, value)`、値返しの `removeAt(items, index)`、安定昇順の `sort(items)`、安定降順の `sortDescending(items)`、`find(items, value)`、`findLast(items, value)`、`contains(items, value)`、`copyList(items)` を追加しました。`unshift` は先頭に任意の値を追加し、値を返しません。`pop` は末尾の要素を削除して返し、空リストでは実行時エラーになります。`find` は最初の一致添字、`findLast` は最後の一致添字を返し、未検出は `-1` とします。`contains` は同じ比較規則で要素の有無を返し、条件・否定条件にも使えます。両sort関数は数値だけ、または文字列だけのリストを受け付け、元の共有リストを直接並べ替えます。代入・関数引数ではリスト参照を共有し、`copyList` は浅いコピーを返します。異種型・入れ子・循環リストを扱い、循環表示は `<cycle>` で停止します。共通例 [shared_lists.dso](drunkspider-prototype/examples/shared_lists.dso)、[find_last.dso](drunkspider-prototype/examples/find_last.dso)、[contains.dso](drunkspider-prototype/examples/contains.dso)、[pop.dso](drunkspider-prototype/examples/pop.dso)、[unshift.dso](drunkspider-prototype/examples/unshift.dso)、型・範囲・Python/Rustテストを追加しました。
- Python版・Rust実験版の `--experimental-functions` に `toUpper(text)` と `toLower(text)` を追加しました。Unicodeの既定の完全な大文字・小文字変換を行い、複数文字への展開と文脈依存の変換に対応します。Pythonは実行環境のUnicodeデータ、RustはUnicode 18.0.0のICU4Xデータを使います。共通例 [case_mapping.dso](drunkspider-prototype/examples/case_mapping.dso) とPython/Rustパリティテストを追加しました。
- `--spidercam` / `--spidercam-step` を関数実行中にも利用できます。関数名・ソース位置・変数を表示し、関数入口とreturn箱でも一歩送りできます。
- Python版・Rust版で不正な文字列やマップ構文の診断位置・案内を改善しました。

## 互換性と制限

- 関数機能は `--experimental-functions` 専用です。通常モードとv0.2.0の公開共通互換範囲は変更しません。
- 関数機能は完全なPython/Rust互換を保証しません。リストは `split` または実験モード限定のリストリテラルで作成し、添字読み書き・`push`・`pop`・`insert`・`removeAt`・`sort`・`sortDescending`・`find`・`findLast`・`contains` で変更・検索できます。`pop` は末尾の要素を返し、空リストではエラーです。両sort関数は同じ型の数値または文字列に限ります。`find` は最初の一致、`findLast` は最後の一致添字を返し、未検出は `-1` です。`contains` は真偽値を返します。代入・関数引数で同じリストを共有し、`copyList` は浅いコピーを返します。値返し式や関数呼び出しの対応範囲は上記の実験制限に従います。
- `weave` / `publish`、並行処理、3次元マップは対象外です。
- `display` のUnicode 18.0.0対応範囲はv0.3.0候補の制限を引き継ぎ、任意のUnicode入力の表示幅は保証しません。

## 作業ツリー検証

2026-12-26の作業ツリー検証では、Pythonテスト549件、Rustユニットテスト179件、Rust CLIテスト154件、Python/Rust共通互換ケース716件が成功し、Rustの書式検査も通過しました。通常のRustテストでは省略されるPython/Rust比較テスト87件も、検証用Pythonを `DRUNKSPIDER_PYTHON` で指定して個別実行し、全件成功しました。関数機能の比較に加え、全fixtureの `check`・`map`・`run` の出力一致を確認しています。Python全体テストは `graphemeu==0.11.0` と `pyunormalize==18.0.0` を入れた検証用仮想環境で実行しました。

配布補助テスト24件も成功しました。タグなし作業ツリーからLinux x86_64向け最適化バイナリを作り、一時ディレクトリ内で仮アーカイブの作成・展開、版表示、同梱Unicode表示サンプル、Python/Rustのオフライン起動を事前確認しました。

2026-12-26にv0.4.0タグからLinux x86_64向けソース・バイナリアーカイブを作成し、アーカイブ展開、版・実行権限、同梱Unicode表示サンプル、オフライン起動、チェックサム、およびソースアーカイブ内のテストを検証しました。Python 549件、Rustユニット179件・CLI154件、共通互換ケース716件、配布補助テスト23件が成功しました。検証レポートの状態は `passed` です。

検証環境はUbuntu 26.04 x86_64、CPython 3.14.4、Rust/Cargo 1.100.1、glibc 2.43、GNU Binutils 2.46です。最適化バイナリが参照するglibcシンボルの上限は2.34でしたが、glibc 2.34以降での実機動作を保証する値ではありません。ネットワーク名前空間プローブは未実施です。この単一環境での検証は、他のディストリビューションやglibc版での動作を保証しません。検証レポートはUnicodeデータのホスト絶対パスを含まず、配布バイナリにもホームディレクトリの絶対パスが埋め込まれないことを確認しました。v0.4.0はタグ付きで検証済みですが、GitHub Releaseとしての公開は未実施です。
