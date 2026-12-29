# Rust実行器（Cargoパッケージ版 0.4.0候補）🦀🕷️

Python版とは別実装で、Python版の置き換えではありません。ここに記す0.4.0は
タグ未作成のCargo候補版です。現在の対象範囲、確認状況、既知の差は
[候補ノート](../RELEASE_NOTES_v0.4.0.md)を参照してください。v0.3.0タグの内容と検証記録は
[v0.3.0リリースノート](../RELEASE_NOTES_v0.3.0.md)に残しています。
ビルドにはRustとCargoが必要です。Cargo依存として `icu_segmenter 2.4.0`（`unstable` feature）
と `sha2 0.10.9` を使用します。`legacy` 実行時にはUnicodeデータは不要です。Rust環境を現在のシェルで
有効にする場合は `. "$HOME/.cargo/env"` を実行してください。

以下の基本コマンドは、このREADMEがある `drunkspider-rust-experiment/` ディレクトリへ移動して実行します。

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
ソース行を表示する場合、ラベル・引用符・エスケープ・省略表示を含む項目全体をUTF-8バイト512バイト以内に収めます。
省略候補では、前後の文脈を表示した合計バイト数を最大化し、合計が同じなら左右の差を最小化し、それも同じなら左側の文脈を優先します。
省略した側は引用符の外に `[truncated: left]`・`[truncated: right]`・`[truncated: left,right]` を表示します。
省略が必要なソース行に非ASCII文字が含まれ、境界を安全に確定できない場合は行と目印を省略します。
位置・原因・ヒントは残り、ファイル名や診断文にソース由来の内容が含まれます。
SpiderCamのソース表示も隠さないため、秘密情報を保護する機能ではありません。
実行前の警告は標準エラーへの書き込みとflushを確認してから実行を開始します。
書き込みやflushに失敗した場合は実行を開始せず終了コード1で停止します。
標準エラーが使えない場合、失敗の詳細を通知できないことがあります。
出口ラベルの `true`・`false` を隣り合う文字の入れ替えで間違えた場合は、
推測として候補を示します。前後の余分な半角スペースには、除去するヒントと
最初の余分な空白の位置を示します。いずれも自動修正はしません。
不明な命令名についても、置き換え後の箱が構文上有効な場合に限り、
`chirp`・`while`・`start`・`if`・`end`・`web` の候補を推測として示します。
候補は箱や道の実行成功を保証しません。

```sh
cargo test
cargo run -- --help
cargo run -- --version
cargo run -- map ../compat-tests/materials/branch.dso
cargo run -- check ../compat-tests/materials/hello.dso
cargo run -- check ../compat-tests/materials/unreachable.dso --strict-unreachable
cargo run -- run ../compat-tests/materials/hello.dso
cargo run -- run ../compat-tests/materials/hello_vertical.dso
cargo run -- run ../compat-tests/materials/hello_curved.dso
cargo run -- check ../drunkspider-prototype/examples/display-spider.dso --coordinate-mode display
cargo run -- run ../drunkspider-prototype/examples/display-spider.dso --coordinate-mode display
cargo run -- run ../compat-tests/materials/straight.dso
cargo run -- run ../compat-tests/materials/branch.dso
cargo run -- run ../compat-tests/materials/cafe.dso
cargo run -- run ../compat-tests/materials/cafe.dso --spidercam
cargo run -- run ../compat-tests/materials/cafe.dso --spidercam-step
```

`map` は元図を行番号付きで表示し、実行箱のソース列・接続元・接続先を一覧にします。
この列番号はUnicode表示セルではなくソースのコードポイント位置です。
`break` はループ直後へ、`continue` は対応するループへ戻る暗黙の遷移先も表示します。
`map` はプログラムを実行せず、条件分岐の接続先は `true`・`false` ごとに表示します。
到達不能な箱は一覧に `[unreachable]` と表示し、従来どおり警告も標準エラーへ出します。
これは準備ツリーに追加したコマンドで、v0.2.0既存配布物の機能ではありません。

### 実験的なUnicode表示セル座標

`--coordinate-mode display` は、Unicode表示幅を使う開発用の実験機能です。
省略時は従来どおり `legacy` で、Unicodeデータを読み込みません。
`display` は隣接する `scripts/unicode-experiment/` を含むソースツリーからビルドする実験機能で、
`./drunkspider-rust-experiment --version` でリリース版と実験的なUnicode表示版を確認できます。
v0.2.0の公開済み配布物と互換保証には含みません。開発ツリーと今後の配布アーカイブでは、
必要なUnicode 18.0.0公式データを `unicode-data/18.0.0/` に同梱し、各データファイルの
SHA-256とUnicode Licenseを含めます。データは実行時にダウンロードしません。
`DRUNKSPIDER_UNICODE_DATA` を指定した場合は同梱データの代わりに指定先を検証します。
v0.3ではUnicode 18.0.0を採用しますが、正式対応は配布・検証完了まで保証しません。

```sh
cargo run -- run path/to/program.dso --coordinate-mode display
```

Rustのリリースバイナリは配布フォルダー内の同梱データを自動で使用します。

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

Python版との教材比較は任意で実行できます。Python版の教材とRust版のテスト教材を、
`check` / `run`、厳格モード、SpiderCam自動・一歩送りで比較します。一歩送りは
全教材の入力終了時に加え、Helloとカフェで最後まで進める場合も比較します。
終了コード・標準出力・標準エラーを検査します。
到達不能な箱の教材は修理前、出口のみ修理後、`start` に接続後の3段階も比較します。
BOM・CRLF・コメントや一歩送りの完了も含めて検査します。
☕が0〜3杯のループについて、0〜3回の繰り返し、一歩送りの完了・中断、
条件の未定義変数も比較します。
☕の上限10000杯で9999・10000・10001回を試すループは、通常・厳格の
`check` / `run` で出力と終了結果を比較します。
10000・10001回の場合はSpiderCamの全表示と一歩送りでの完了・☕切れ、
最後の条件直前での中断も比較します。
連続する2つのループでも☕の共有、残量と一歩送りの中断を比較します。
20個のループを順につなぎ、0・1・10・19・20・21杯で
途中の☕切れ、各ループの出力、完走時の残量、一歩送りの中断も比較します。
入れ子のループについても外側と内側の条件、☕の共有と一歩送りの中断を比較します。
外側を複数回まわり、そのたび内側を初期化する入れ子も比較します。
ループ内で条件分岐し、選んだ経路によって出力と終了が変わる場合も比較します。
分岐先の未定義変数について、到達する場合としない場合、☕切れとの順序も比較します。
36桁の値に加算した際の丸めと、その結果による条件分岐も比較します。
34桁の最大整数への加算では、35桁への繰り上がりと偶数丸めの境界、
コピーした元の値との比較・分岐、一歩送りの中断も比較します。
37桁の値で下位3桁の偶数丸めを繰り返す場合も、一歩送りを含めて比較します。
Pythonの整数表示上限640桁および4300桁の前後で、計算結果の出力も比較します。
4301桁まで計算した値どうしの大小・等価比較も確認します。
640桁の上限ではSpiderCam自動・一歩送りも比較します。
大きな値の加算が丸められて進まないループと、☕切れや一歩送りの中断も比較します。
文字列エスケープやUnicodeの出力、後続の箱の位置と一歩送りの中断も比較します。
未定義変数の名前候補は、Pythonの照合順序、類似度0.8の境界・同点順位、
199〜300文字の名前における頻出文字の除外境界も比較します。
ループ内で初期化された変数だけが候補になることも確認します。
分岐先の構文ミスを直した後に実行時エラーを発見・修理する手順も比較します。
上向き・左向きの分岐についても、選択された経路の出力や実行時エラーを比較します。
一歩送りの不正な操作や、不正なUTF-8制御入力を必要になるまで読まず、
先行出力と停止フレームが両版で一致することも確認します。
同じ変数を参照する再代入、未定義の右辺と評価順、一歩送りの中断も比較します。
`if` と☕0杯の `while` の条件で、左右の未定義変数と☕切れの優先順も比較します。
整数リテラルの有効桁数と先頭のゼロを、代入・出力・加算・条件式で比較します。
符号付き・小数・区切り文字付きなどの未対応な数値表記も、同じ箇所で診断を比較します。
ループ内で値をコピーし、コピー元とコピー先を別々に更新する場合も比較します。
Unicodeを含むループの座標制限と、文字列をエスケープに直した後の実行も比較します。
不正なUTF-8のソースについて、BOMや日本語・絵文字の後を含むバイト位置も比較します。
未対応マップ文字の診断では、引用符や不可視文字の一致と、結合文字の既知の表記差を確認します。
500回の代入を含む大きめの直線マップで、Unicode出力と後続エラーも比較します
（大きなマップのSpiderCamは対象外です）。
100個の `if` が連続するマップでは、先頭・途中・最後の出口、
未定義変数や未選択の出口にある構文エラー、一歩送りの完了・中断も比較します。
Python版の日本語付き飼育入門サンプルも、通常・☕切れ・コメントで戻り道を切った場合に
両版の実行、点検、SpiderCamの結果を比較します。
Linuxの `/dev/full` を使い、両版が出力失敗を通知して正常終了しないことも確認します。
Pythonは終了時の追加flushエラーで終了コードが異なる場合があります。
Pythonの標準出力がASCII strictの場合、表せない文字の出力はエラーとなります。
同じ環境変数でもRustはUTF-8バイトを書き出すことを確認します。
この出力失敗と文字コードの差はv0.5の既知差として維持し、`/dev/full`と
`PYTHONIOENCODING`を使う任意parityテストで回帰を確認します。
Linuxでは一歩送り中のSIGINT（Ctrl+C）の既知の差も、`kill` コマンドを使って確認します。

次の追加parityコマンドは、リポジトリルートから実行します。

```sh
DRUNKSPIDER_PYTHON=/path/to/python cargo test --offline --locked \
  --manifest-path drunkspider-rust-experiment/Cargo.toml --test parity -- --ignored
```

`DRUNKSPIDER_PYTHON` を省略した場合は `python3` を使います。Pythonのバージョンにより
挙動が異なる可能性があるため、比較に使ったバージョンを確認してください。
通常の `cargo test` はPythonを必要とせず、この比較は実行しません。
2026-12-29の確認では、CPython 3.14.4を指定してignoredの87件を実行し、既知の差を確認するケースを含め
全件がテストに記述された期待値を満たしました。87件すべてが両CLIの出力完全一致を要求するわけではありません。

## v0.2の共通互換テスト

v0.2の公開判定に使う固定共通互換範囲は47ケースです。`compat-tests/` にはこれに加えて、
実験的な `display` 座標モードのケースと、v0.5開発用の関数互換ケースがあります。
関数ケースは両CLIを `--experimental-functions` 付きで実行しますが、v0.2の公開範囲や
関数機能の安定版昇格を意味しません。成功時の出力と副作用に加え、添字・スライスの失敗時は
終了コード、エラー分類、ソース位置を比較します。
リポジトリのルートから次を実行します。

```sh
python3 compat-tests/run.py
```

このランナーはPython版とRust版を同じケースで実行し、終了コード・出力・診断分類と位置などを検査します。
`DRUNKSPIDER_RUST_BINARY` に実行ファイルのパスを指定するとCargoビルドを行わず、そのバイナリを使います。
リポジトリ同梱のUnicodeデータがある場合はそれを使って `display` ケースを実行し、
`DRUNKSPIDER_UNICODE_DATA` があれば指定先を使います。Unicodeデータが必要なケースは、
データが見つからない場合だけスキップします。
実験ケースでは全角文字の横・縦接続、表示指定のないクモ絵文字とVS16付きクモ絵文字の1/2マス幅、
結合文字を含むクラスタ（タグ旗と通常旗にはMn・Mc・Meをそれぞれ追加し、旗の前・両方の旗順で間に置いたMn・Mc・Me、同一Mnの反復、さらにMn・Mc・Meをそれぞれ2回連続で置いたケースと3種すべてを順方向・逆方向で連続して置いたケースも検証）、地域指標記号2個ずつの旗とVS15/VS16を追加した場合の幅、および3個目が単独で残る場合の幅（幅不明として停止）、非RGIのクモZWJ列と非修飾対象への肌色修飾子の拒否、RGI通常旗・タグ旗（イングランド、スコットランド、ウェールズ）・キーキャップ・ZWJ絵文字の幅（キーキャップはVSなし・VS15で1マス、VS16で2マス）、不完全なタグ旗の `check` / `run` 拒否、肌色修飾子・ZWJの組み合わせを含む絵文字の2マス幅、©のVS15/VS16による1/2マス幅、幅不明・不正な表示指定に対する停止と診断位置、および全角文字の後でも診断列がコードポイント基準であることを両版で照合します。
上記の ignored parity テストは追加の比較実験であり、共通コーパスの代わりにはなりません。

## 互換性の整理と優先順位

1. **作品の実行に影響する差**を優先して調査し、再現テストと仕様の確認後に修正します。
   ☕の共有や34桁精度の丸めは言語のルールであり、両版で維持します。
2. **両版共通の実装制限**であるUnicode座標の制限は、言語仕様とは決めつけず
   改善候補として扱います。対応には両版の互換性と既存作品の検証が必要です。
   当面は文字列のUnicodeエスケープを診断で案内します。
3. **診断だけの差**にはファイル名の表示や、一部の文字のエスケープ表示が含まれます。
   実行結果への影響と変更による互換性を確認してから揃えます。
4. **環境・設計依存の差**にはSIGINT時の終了方法、出力失敗時の終了コード、
   Pythonの出力先文字コードとRustのUTF-8バイト出力があります。入力の先読みは、
   共通fixtureで再現した境界ごとに両版の挙動を照合します。
   現在は差を明記し、再現条件ごとに修正の費用と効果を検討します。

Windows・macOS、Pythonの別バージョン、上記以外の大規模な分岐形状などは
未確認であり、実装差があると決めつけません。

3つのHello教材の期待出力は `Hello, World!`、straightは `0`、
branchは `販売できるよ！` です。
カフェは `300`、`600`、`900`、`目標達成！閉店します` を出力します。
`unreachable.dso` の厳格な点検は意図的に警告を出し、終了コード2で拒否します。
コマンドはこのフォルダーで実行します。
`-h` または `--help` でコマンドとオプションの使い方を確認できます。
長いオプションは一意に決まる範囲で省略できます（例：`--str`）。
曖昧な省略（例：`--spider`）はエラーです。
コマンドを間違えた場合は入力された名前と、使える `run` / `check` を表示します。
現在読めるのは、先頭の `[☕ = 数字]` と、四方向の矢印・線・角を使った
道と `if` / `else if` / `else` / `while` です。`start` は1つ、`end` は1つ以上必要です。
`else if` は直前の条件箱の `false` 出口から接続し、`else` は入力経路を唯一の出口へ
通すだけの箱です。どちらも追加の☕を消費しません。
`start` から到達できない箱は警告されますが、通常モードでは実行しません。
到達不能な箱の構文や道も点検し、構文エラーや☕を消費しない閉路は拒否します。
箱の構文エラーや接続の追跡中に見つかったエラーは到達不能の判定より前に通知します。
箱の入出力不足や未接続線は到達不能の警告と併せて通知します。一方、到達不能な箱の
未定義変数は実行されないため、通常モードでは実行時エラーになりません。
閉路の検査は接続エラーがない場合に行うため、先に接続エラーを修理すると、
それまで表示されなかった閉路エラーが見つかることがあります。
到達不能な箱に出口をつないで接続エラーを直しても、`start` からつながるまでは
到達不能の警告が残り、厳格モードでは拒否されます。
横の道では `[start]──→[chirp(42)] → [end]` のように `─` を置けます。
線は箱と矢印の両方に隙間なく接する必要があり、矢印と箱の間には空白を置けます。
Python版の座標制限に合わせ、同じ行のそれ以前の箱に非ASCII文字がある場合、
その後の `─` を使う接続はまだ拒否します。直接の `→` は使えます。
座標を特定できない接続は位置と修正ヒントを表示します。
矢印の接続先がない場合や出口ラベルを指している場合も、矢印の位置を表示します。
線と矢印の隙間、道の途切れや線・角の向き違いは、位置と修正ヒントを表示します。

```text
[start]
│
↓
[chirp("Hello, World!")]
↓
[chirp("こんにちは！")]
↓
[end]
```

縦の道は箱の幅の中なら左端以外にも接続でき、箱と `↓` の間に `│` を
0個以上置けます。線と矢印は同じ列で隣接する行につなぎ、間に空行や
コメントを入れないでください。Python版の座標制限に合わせ、箱の中の
非ASCII文字以降の列には接続できません。線は `─ │ ┌ ┐ └ ┘` を使えます。
同じ行の後方に線や角があるため非ASCII文字が使えない場合は、文字列内の
`\u{1F577}` のようなエスケープを使うと、同じ文字を出力できます。
例えば次の道も実行できます。

```text
[start]→[web n = 40]
        ↓
        [n = n + 2]→[chirp(n)]
                    ↓
                    [chirp("ok")]→[end]
```
マップの前後の空行と単独行の `//` コメント、UTF-8 BOM、CRLFに対応します。
命令箱は文字列出力、`[web count = 0]` や `[🕸 count = 0]` による
非負整数の代入、`[copy = count]` のような変数からの代入、
`[count = count + 1]` のような2つの数値または変数の加算、
`[count = 1]` による再代入、`[chirp(count)]` や `[chirp(42)]` による
変数・数値の表示に対応します。変数名はASCII英字・数字・`_` で、先頭は数字不可。
`web` 自体も変数名として使用できます。
`if` は `true`・`false` または2つの数値/変数の `<`、`<=`、`>`、`>=`、
`==`、`!=` 比較を条件にでき、`[true]` と `[false]` の両出口が必要です。
選択した道だけが実行され、`if` は☕を消費しません。
`while` は同じ条件と出口を使い、trueの道へ進むたびに☕を1杯消費します。
残りが0杯なら本体へ入る前に実行時エラーになり、すでに出力した内容は残ります。
falseの場合は☕が0杯でも進めます。☕を消費しない閉路は実行前に拒否します。
`for (count = 1; count <= 3; count = count + 1)` は初期化・条件・更新を持ち、
trueの道へ進む前に☕を消費します。制御変数はループ中だけ共有変数を隠し、
ループ終了後は同名の共有変数が再び見えます。ループ本体での制御変数の再代入、
同名の入れ子ループ、関数引数・ローカルとの名前衝突、外側の共有変数がない場合の
ループ終了後参照はコンパイル時エラーです。例は
[for_loop.dso](examples/for_loop.dso) を参照してください。初期化・更新は単純な代入に
加え、`--experimental-functions` では値を返すユーザー定義関数の直接呼び出しと、
`index = next() + 1` のような加算式内や `length(nextText())` のような値返し組み込み関数の
引数内、`outer(inner())` のような関数引数内の呼び出し、`for` 条件内の真偽値関数呼び出し、
`containsText(nextText(), "x")` のようなpredicate引数内の呼び出し、
`nextCheck() < 3 < secondCheck()` のような比較連鎖内の呼び出しと短絡、
`(nextCheck() < 3) && (enabled())` のような比較と真偽値関数の論理式にも対応します。
ORでは左辺が真なら右辺関数を呼ばず、左辺が偽のときだけ右辺を評価します。
`((nextCheck() < 3) && (enabled())) || (fallback())` のような混在条件でも、
各演算子の短絡と関数呼び出し順を保ちます。
`!(finished())` のように真偽値関数の結果を否定する条件も使えます。
条件関数の結果が `false` なら、☕が0杯でも本体には入らず正常に終了します。
結果が `true` なら関数内の副作用が先に起き、その後、本体へ入る前に☕切れになります。
戻り値が真偽値でなければ、☕切れより先に条件の型エラーになります。
論理式には真偽値を返すユーザー定義関数呼び出しも含められます。
比較式の代入も利用でき、`next() == 1` のように関数呼び出しを含められます。
呼び出しは短絡評価に従います。論理式のオペランドは実行時に真偽値として検査し、
比較式は通常の比較型規則で評価します。比較式と真偽値関数呼び出しは
`(next() == 1) && (isEnabled())` のように同じ論理式内で組み合わせられます。例は
[for_function_calls.dso](examples/for_function_calls.dso) と
[for_initializer_function_no_caffeine.dso](examples/for_initializer_function_no_caffeine.dso) と
[for_initializer_function_before_caffeine_error.dso](examples/for_initializer_function_before_caffeine_error.dso) と
[for_break_skips_update_function.dso](examples/for_break_skips_update_function.dso) と
[for_break_restores_shared_variable.dso](examples/for_break_restores_shared_variable.dso) と
[for_nested_break_update_scope.dso](examples/for_nested_break_update_scope.dso) と
[for_nested_continue_update_scope.dso](examples/for_nested_continue_update_scope.dso) と
[for_update_function_before_caffeine_error.dso](examples/for_update_function_before_caffeine_error.dso) と
[for_builtin_arguments.dso](examples/for_builtin_arguments.dso) と
[for_nested_function_calls.dso](examples/for_nested_function_calls.dso) と
[for_function_condition.dso](examples/for_function_condition.dso) と
[for_predicate_condition.dso](examples/for_predicate_condition.dso) と
[for_comparison_condition.dso](examples/for_comparison_condition.dso) と
[for_logical_condition.dso](examples/for_logical_condition.dso) と
[for_condition_function_loop_variable_argument.dso](examples/for_condition_function_loop_variable_argument.dso) と
[for_condition_nested_function_arguments.dso](examples/for_condition_nested_function_arguments.dso) と
[for_condition_function_default_arguments.dso](examples/for_condition_function_default_arguments.dso) と
[for_condition_explicit_argument_skips_default.dso](examples/for_condition_explicit_argument_skips_default.dso) と
[for_condition_update_function_arguments.dso](examples/for_condition_update_function_arguments.dso) と
[for_logical_or_condition.dso](examples/for_logical_or_condition.dso) と
[for_mixed_logic_condition.dso](examples/for_mixed_logic_condition.dso) と
[for_negated_function_condition.dso](examples/for_negated_function_condition.dso) と
[for_false_function_condition_no_caffeine.dso](examples/for_false_function_condition_no_caffeine.dso) と
[for_true_function_condition_no_caffeine.dso](examples/for_true_function_condition_no_caffeine.dso) と
[for_non_boolean_function_condition_no_caffeine.dso](examples/for_non_boolean_function_condition_no_caffeine.dso) と
[for_logical_header.dso](examples/for_logical_header.dso) と
[for_comparison_header.dso](examples/for_comparison_header.dso) と
[for_mixed_logic_header.dso](examples/for_mixed_logic_header.dso) を参照してください。
`each item in expression` は `--experimental-functions` 専用です。対象式を初回入場時に
一度だけ評価し、結果がリストでなければ☕残量に関係なく実行時エラーにします
（文字列は反復できません）。外側のリスト要素と順序を浅くスナップショットして
反復するため、本体で外側のリストを変更しても対象列は変わりませんが、要素が入れ子
リストなら同じリストを参照し、その変更は反映されます。要素変数は読み取り専用で、
同名の共有変数をループ中だけ隠し、`false` 出口後は共有変数を再び見せます。
各要素の本体へ入る前に☕を1杯消費し、次の要素がなければ☕を消費せず `false` へ進みます。
同名のローカル・関数引数との衝突、要素変数への本体内代入、同名の入れ子ループ、
外側の共有変数がない場合のループ終了後参照はコンパイル時エラーです。`each` 箱には
`[true]`・`[false]` の出口が必要で、入力経路は最大2本です。
共通の実行例は [each_loop.dso](../drunkspider-prototype/examples/each_loop.dso) です。
Rust版でも次のコマンドで実行できます。

```sh
cargo run -- run ../drunkspider-prototype/examples/each_loop.dso --experimental-functions
```

`[break]`・`[continue]` は通常の矢印の出口を描かない制御移動です。最も内側の
実行中ループを対象とし、`break` は条件を再評価せずその `[false]` 出口へ進みます。
`continue` はループへ戻り、`while` は条件を再評価し、`for` は更新してから条件を
判定し、`each` はスナップショットの次の要素へ進みます。制御移動自体は☕を消費せず、
次の本体へ入る場合は通常のループ規則に従います。ループ外の箱はコンパイル時エラーです。
共通例：

```sh
cargo run -- run ../drunkspider-prototype/examples/loop_break.dso
cargo run -- run ../drunkspider-prototype/examples/loop_continue.dso
```

整数は先頭のゼロを除いて最大34桁です。未定義変数は実行時エラーになり、
それまでに出力した内容は残ります。
未定義変数や☕切れの実行時エラーでは、該当する箱の行・コードポイント位置、
ソース上の印と対処のヒントを標準エラーに表示します。未定義変数については、
その時点ですでに代入された似た名前があれば、最大3件を候補として表示します。
加算結果はPython版と同じ十進34有効数字・最近接（同距離は偶数側）に丸めます。
結果は35桁以上にもなり、代入後の値をさらに計算できます。
大きな値への小さな加算は丸めによって値が変わらない場合があり、
ループ条件がfalseにならずに☕切れになることがあります。
文字列のエスケープは
`\"`、`\\`、`\n`、`\t`、Unicodeスカラー値の `\u{1F577}` に対応します。
☕は0〜10000杯で、すべてのループで共有します。☕はCPU時間やメモリの上限ではありません。

`run --spidercam` は各箱の実行前と終了時の位置、変数、☕残量を
標準エラーに表示します。`--spidercam-step` は同じ表示を行い、各箱の実行前に
Enterで進行、`q` とEnterまたは入力終了で中断します（終了コード130）。
中断や実行時エラーより前に出力した内容は残ります。
LinuxでCtrl+C（SIGINT）を受けた場合、Python版は中断メッセージを表示して
終了コード130を返しますが、Rust版はシグナルで直接終了し、中断メッセージは出ません。
この差はv0.5の既知差として維持し、Linux専用の任意parityテストで両方の動作を確認します。
シェル上の終了ステータスは通常130ですが、親プロセスからはシグナル終了として見えます。
Linuxの一歩送り待機中に限り、両版とも中断前の出力が残ることを確認しています。
他のOSや実行中の別のタイミングでは未確認です。
一歩送りの制御入力が不正なUTF-8の場合は、両版とも必要な制御行を読み込んだ時点で
エラーになり、それまでの出力を保持します。複数ステップ後に不正バイトがある場合も、
同じフレーム数と制御I/OエラーになることをLinux・CPython 3.14.4で確認しています。
両方を指定しても表示は1回です。表示には変数やソース全体が含まれるため、
ログ共有時は秘密情報に注意してください。`check` では使用できません。

それ以外の構文や道はエラーとして拒否します。3項以上の計算などは未対応です。
`check` は現在の対応範囲の構文と道を実行せずに点検します。
ソースファイルの末尾に改行がなくても、有効なマップは点検・実行できます。
末尾改行がある場合も実行結果は同じです。構文がファイル末尾で未完の場合は、末尾を診断位置として扱います。
`run` / `check` に `--strict-unreachable` を付けると、到達不能な箱がある場合は
警告の後に終了コード2で拒否し、`run` でも何も実行しません。オプションは
コマンドの前やファイル名の前後に置けます。警告は行・コードポイント位置、ソース上の印と
対処のヒントを標準エラーに出します。コンパイルエラーの詳細など、Python版の
診断との互換性は未完成です。入力・コンパイルエラーは終了コード2、
出力エラーは1、正常終了は0です。実装していない構文を実行したふりはしません。
出力やSpiderCamの表示に失敗した場合、途中まで書き込まれている可能性を通知します。
SpiderCamの操作入力が失敗または中断した場合は、対象ファイル名も表示します。
標準エラーへの警告・エラーの書き込みが失敗した場合も終了コード1で停止します。
警告の書き込みに失敗した場合は実行を開始しません。標準エラーを使えない場合、
エラーの詳細自体は表示できません。
`-` で始まるファイル名は `cargo run -- run -- -program.dso` のように
`--` の後に指定できます。`--` 以降はオプションとして扱いません。
単独の `-` は標準入力ではなく、名前が `-` のファイルとして扱います。
Python 3.14版に合わせ、`-1` や `-.5` のように `-` の後がASCII数字、
または `.` とASCII数字で始まる名前は `--` なしでもファイルとして扱います。
ASCII以外の数字を含む名前などは `--` の後に指定してください。
存在しないファイルやディレクトリの指定など、読み込みに失敗した場合は
`cannot read` とパス、OSのエラーを表示します。Python版とは表記が異なりますが、
いずれも実行前に終了コード2で拒否します。OSによって原因の文言は変わります。
診断のファイル名は指定されたパスを表示するため、`./file.dso` の `./` などは
Python版の `Path` による表記と異なることがあります。
不正なUTF-8は1始まりのバイト位置を表示し、☕宣言の誤り、禁止文字、
実行マップの欠落もPython版と同じ形式で通知します。
☕を消費しない閉路は、それぞれの閉路にある箱の位置とソース上の印を表示します。
`start` の不足・重複や `end` の不足も、対象位置を示して実行前に拒否します。
箱の入出力不足・入力の合流、出口不足や孤立ラベル、未接続の線は、
見つかった位置と内容をまとめて表示します。
出口の重複も経路を点検したうえで、到達不能の警告や他の接続エラーと併せて表示します。
分岐出口のラベルの位置ずれ・隙間・接続先などの誤りも、位置と原因を表示します。
マップ中の未対応文字や行末コメントも、その位置と修正ヒントを表示します。
開発ソースでは行頭の `weave`・`publish` 宣言を未対応として明示します。
`function` 宣言は既定では従来どおり拒否しますが、`--experimental-functions` で同期スカラー関数・論理条件・行入力を試せます。
禁止文字検査後、☕宣言やマップ解析より先に未対応のモジュール宣言を検査します。
コメントや箱内文字列は対象外で、依存ファイルは読み込みません。`wb`・`pb` などの略語も読み替えません。
対応する `]` や文字列の引用符がない箱、入れ子の箱も、箱の先頭を示して拒否します。
未知の命令名や出口ラベルの余分な空白も箱の位置を表示します。
代入や `chirp` の不正な式も箱の位置を表示します。
`chirp` の不正な文字列エスケープも、箱の位置と原因を表示します。
`if` / `while` の不正な条件や条件中の大きすぎる整数も、箱の位置と原因を表示します。
代入・加算・`chirp` の整数が大きすぎる場合も、箱の位置と原因を表示します。
未対応文字の表記はRustのUnicode判定を使うため、結合文字などはPython版と
異なるエスケープ表示になることがあります。例えばU+0301は、LinuxのPython 3.14.4では
その文字を表示し、Rust版では `\u0301` と表示します。エラー位置と終了コードは同じです。
複数の箱も実行前にすべて点検し、後ろに不正な箱があれば何も出力しません。

### 実験的な数値・文字列・真偽値関数と論理条件

`--experimental-functions` は準備ツリー専用で、v0.2.0の配布物や互換保証には含みません。
現在のRust実装は、数値・文字列・真偽値の引数と戻り値、関数間呼び出しと再帰を扱います。
末尾の引数には整数・文字列リテラル、前の引数、または `web` / `🕸` で明示する共有値を使った
加算・文字列連結式の既定値を指定できます。括弧のネスト上限は256です。
既定値の省略と明示のどちらにも対応します。
`true` / `false` のリテラルを既定値にも指定できます。
引数・戻り値には整数・文字列・真偽値・変数を使えます。数値の `+` は加算、文字列どうしの
`+` は連結として左結合で評価され、異なる型の混在と真偽値の加算は拒否されます。
項は括弧でグループ化でき、括弧のネスト上限は256です。
数値加算式と文字列連結式は `chirp(...)` からも直接表示できます。
実験モードの `length(text)` は文字列式のUnicodeコードポイント数を整数で返し、
代入・加算・比較・関数引数と戻り値・`chirp(...)` に使えます。
単独の `[length(text)]` は結果を捨てます。引数は1つの文字列に限られ、
空文字列は0、結合文字もそれぞれ1コードポイントとして数えます。
整数や真偽値を渡すと実行時エラーになります。既定値では `trim(web source)` や
`length(text)` のような値返し組み込み関数も使え、省略時だけ評価します。
前の引数と `web name` を参照できます。ユーザー定義関数呼び出しも既定値全体・加算項・
値返し組み込み関数の引数として使え、省略時だけ評価します。例は
`../drunkspider-prototype/examples/function_call_defaults.dso` を参照してください。
Python/Rust共通の例は `../drunkspider-prototype/examples/builtin_function_defaults.dso` です。
同じ範囲で使える `trim(text)` はUnicode 18.0.0の `White_Space` 25文字だけを前後から除きます。
文字列内部や結合文字などは変更せず、U+001C〜U+001F・U+180E・U+200B・U+FEFFは除きません。
引数は1つの文字列に限られ、整数や真偽値は位置付きの実行時エラーになります。
`toString(value)` は整数・真偽値・文字列を明示的に文字列へ変換します。
整数は通常の十進表記、真偽値は `true` / `false` です。
結果が10,000コードポイントを超える場合に限り、先頭9,999コードポイントと `…` に省略します。
`replace(text, old, new)` は3つの文字列を受け取り、重ならない一致をすべて置換します。
大文字・小文字を区別し、正規化は行いません。`old` が空なら実行時エラー、
`new` が空なら一致部分を削除します。
`substring(text, start, end)` は0始まりのUnicodeコードポイント位置で切り出し、
`start` を含み `end` を含みません。文字列の長さを超える位置は末尾へ丸め、
`start >= end` なら空文字列を返します。負の添字と文字列・真偽値の添字は実行時エラーです。
`containsText(text, part)`・`startsWith(text, part)`・`endsWith(text, part)` は、
2つの文字列をコードポイント列として大文字・小文字を区別して判定します。
空の `part` は常に一致し、結果は条件・真偽値の値として利用できます。
`findText(text, part)`・`findTextLast(text, part)` は最初・最後の一致位置を
0始まりのUnicodeコードポイント数で返し、一致しない場合は `-1` を返します。
空の `part` はそれぞれ `0`・文字列の長さを返します。
`toNumber(value)` は整数値をそのまま返すか、ASCII数字・任意の先頭符号・
34桁以下・余分な先頭ゼロなしの整数文字列を数値に変換します。
`canConvertToNumber(value)` は同じ変換が可能かを真偽値で返します。
真偽値は数値に変換できず、不正な文字列を `toNumber` に渡すと実行時エラーです。
`normalizeNFC(text)` は Unicode 18.0.0 のNFCで正規化した文字列を返します。
元の値は変更せず、互換正規化や文字列比較の暗黙正規化は行いません。
共通例は `../drunkspider-prototype/examples/normalize_nfc.dso` です。
`split(text, separator)` はフラットな文字列リストを返し、`join(items, separator)` は
その文字列要素を区切り文字列で結合します。空の区切りではUnicodeコードポイントごとに分割し、
先頭・末尾・連続する空要素も保持します。`length` はリスト要素数を返し、
`chirp` と `toString` は `["a", "b"]` の形式で表示します。
共通例は `../drunkspider-prototype/examples/split_join.dso` です。
実験モードでは代入と関数引数で同じリストを共有し、`items[index]` で読み取り、
`items[index] = value`、`push(items, value)`、`unshift(items, value)`、`removeValue(items, value)`、
`insert(items, index, value)`、
`removeAt(items, index)`、`pop(items)`、`shift(items)`、`reverse(items)`、`clear(items)`、
`sort(items)`、`sortDescending(items)` で変更できます。
`unshift` は共有リストの先頭へ任意の値を追加し、値は返しません。
`insert` は0以上・現在の要素数以下の整数添字を受け取り、その位置の前に要素を追加します。
`removeAt` は0以上・リスト長未満の整数添字の要素を削除して、その値を返します。
`pop` は末尾の要素を削除して返し、空リストでは実行時エラーになります。
`shift` は先頭の要素を削除して返し、空リストでは実行時エラーになります。
`removeValue` は `find` と同じ循環対応の構造比較で最初に一致した要素を削除し、
一致する要素がなければ実行時エラーになります。
`reverse` は共有リストを直接逆順にし、値は返しません。
`clear` は共有リストの全要素を削除し、値は返しません。
`sort` と `sortDescending` は数値だけ、または文字列だけのリストをそれぞれ安定昇順・安定降順で並べ替えます。
`find(items, value)` は先頭から、`findLast(items, value)` は末尾から検索し、
それぞれ最初・最後の一致添字を返します。未検出は `-1` で、
リスト同士は循環にも対応した構造比較で照合します。
`contains(items, value)` は同じ一致規則で要素の有無を真偽値で返します。
`copyList(items)` は外側だけを複製する浅いコピーです。`split` 由来のリストへ
任意の値を追加して入れ子リストも作れます。`--experimental-functions` では
`[]` と `[1, "a", [true]]` のような空・入れ子リストリテラルも使えます。
要素式は左から評価し、末尾カンマは許可しません。通常モードは変更しません。
例は [list_literals.dso](../drunkspider-prototype/examples/list_literals.dso) です。
`--experimental-functions` では文字列・リストに `value[start:end]` の読み取りスライスも使えます。
端点は省略でき、範囲外は長さに丸めます。文字列はUnicodeコードポイント単位、
リストは外側だけの浅いコピーです。対象と端点は左から一度ずつ評価し、
負値・非整数は実行時エラー、スライスへの代入はコンパイル時エラーになります。
共通例は [slices.dso](../drunkspider-prototype/examples/slices.dso) です。
文字列は `text[index]` でUnicodeコードポイントを1つ読み取れます。
負値・非整数・範囲外は実行時エラーで、文字列への添字代入はできません。
例は [string_indexing.dso](../drunkspider-prototype/examples/string_indexing.dso) です。
最後の一致、未検出、型違い、空・入れ子・循環リストの検索例は
`../drunkspider-prototype/examples/find_last.dso` です。
有無判定と真偽値条件・否定条件の例は
`../drunkspider-prototype/examples/contains.dso` です。
値返しと別名参照への削除反映は
`../drunkspider-prototype/examples/pop.dso` で確認できます。
先頭からの値返しと別名参照への反映は
`../drunkspider-prototype/examples/shift.dso` で確認できます。
最初の一致削除と構造比較は
`../drunkspider-prototype/examples/remove_value.dso` で確認できます。
共有リストの反転は
`../drunkspider-prototype/examples/reverse.dso` で確認できます。
共有リストを空にする操作は
`../drunkspider-prototype/examples/clear.dso` で確認できます。
先頭追加と別名参照への反映は
`../drunkspider-prototype/examples/unshift.dso` で確認できます。
共通例は `../drunkspider-prototype/examples/shared_lists.dso` です。
`toUpper(text)` と `toLower(text)` はUnicode 18.0.0の既定の完全な大文字・小文字変換を行い、
複数文字への展開や文脈依存の小文字化にも対応します。ロケール固有の変換と正規化は行いません。
共通例は `../drunkspider-prototype/examples/case_mapping.dso` です。
数値式と数値比較の値には `web name` / `🕸 name` で共有値を明示参照でき、
同名の引数やローカル値より共有値を優先します。
関数定義は☕宣言後・メインマップ前に置き、
関数マップは `[function start]` から始めます。
`returns` を付けた関数は `[return expression]` で値を返し、
`returns` のない関数は `[return]` または `[end]` で呼び出し元に戻ります。
戻り値には数値式のほか、数値比較・真偽値条件・論理式を使えます。
戻り値のある関数は代入箱で呼び出すほか、`chirp(function(...))` で直接表示できます。
戻り値のない関数は `[greet()]` のような箱で呼び出せますが、代入・`chirp(...)`・条件・
戻り値式には使えません。
真偽値を返す関数は `if` / `while` 条件、`!`・`&&`・`||` の条件式、
条件の代入・`chirp(...)` からも呼び出せます。条件の論理演算は短絡評価され、
戻り値は `[return relay(value)]` や `[return (relay(value))]` のように
別の関数から直接返せます。真偽値の戻り値は `[return !(relay(value))]` のように否定できます。
呼び出し深度の上限は256です。
比較値としてユーザー定義関数を直接呼び出せるほか、比較値式内にも呼び出しを埋め込めます
（例：`if(0 < score() + 1 < limit)`、`chirp(3 < length(toString(score())))`）。
比較全体を括弧で囲む形式にも対応し、比較値は左から右へ一度ずつ評価します。
比較が偽になった後の値・呼び出しは短絡し、通常の比較と同じ型検査を保ちます。
条件、比較結果の代入・表示、関数のreturnで利用できます。
共通例 [function_comparison_expressions.dso](../drunkspider-prototype/examples/function_comparison_expressions.dso)
は比較値式、評価順、return、条件、短絡を示します。
`outer(inner())` のように関数呼び出しを別の関数の引数全体として渡せるほか、
`total(bump() + 1, 0)` のようにその引数式の加算項や、
`echo(length(trim(phrase())))` のようにその引数内の値返し組み込み関数の引数にも
直接呼び出しを置けます。既定値でも全体の直接呼び出し、加算項、値返し組み込み関数の引数内に呼び出しを置けます。
さらに代入・`chirp`・returnの通常スカラー値式と、関数引数外の値返し組み込み関数引数にも
呼び出しを埋め込めます。呼び出し・加算項・組み込み引数は左から順に一度ずつ評価します。
論理式では真偽値関数をオペランドとして呼び出し、比較連鎖内の呼び出しと組み合わせられます。
`&&` / `||` の短絡、否定、条件・代入・`chirp`・returnの評価順を保ちます。
共通例 [function_logical_expressions.dso](../drunkspider-prototype/examples/function_logical_expressions.dso)
は評価順、短絡、共有状態更新を示します。`containsText(text, word())` のように
組み込みpredicate引数内へ関数呼び出しを置けます。
例 [function_predicate_arguments.dso](../drunkspider-prototype/examples/function_predicate_arguments.dso)
は条件・論理式・returnでの呼び出し、短絡、共有状態更新を示します。
[nested_function_arguments.dso](../drunkspider-prototype/examples/nested_function_arguments.dso) は
ネストした呼び出しの結果と複数引数の左から右の評価を示します。
[function_value_expressions.dso](../drunkspider-prototype/examples/function_value_expressions.dso) は
通常式、組み込み引数、共有状態の更新順を示します。

同じフラグで、`if` / `while` 条件に括弧付きの `true`・`false` または数値比較を使えます。
数値比較の左右辺でも加算連鎖と括弧グループを利用できます。
比較演算子を連鎖でき、比較も論理演算も左から短絡評価します。`!` で否定したり、
`&&`・`||` で組み合わせたりでき、ANDはORより優先されます。
真偽値リテラルや条件式の結果を `chirp(...)` から直接表示できます。
実験モードでは比較結果を変数に保存し、コピー、`chirp(...)`、`if` / `while` 条件に
使えます。数値どうしと真偽値どうしの等値比較に対応し、真偽値と数値の等値比較は
異なる型として扱います。文字列どうしの比較にも対応しますが、真偽値の順序比較や真偽値の加算は未対応です。
関数の引数・戻り値と、真偽値リテラルの既定値には真偽値を使えます。
通常モードの構文は変わりません。

```sh
cargo run -- run examples/logical_conditions.dso --experimental-functions
cargo run -- run examples/comparison_assignment.dso --experimental-functions
cargo run -- run examples/boolean_function_values.dso --experimental-functions
cargo run -- run examples/boolean_function_conditions.dso --experimental-functions
cargo run -- run examples/function_comparison_conditions.dso --experimental-functions
cargo run -- run examples/function_comparison_returns.dso --experimental-functions
cargo run -- run ../drunkspider-prototype/examples/function_comparison_expressions.dso --experimental-functions
cargo run -- run examples/function_return_calls.dso --experimental-functions
cargo run -- run examples/void_functions.dso --experimental-functions
cargo run -- run examples/string_function_values.dso --experimental-functions
cargo run -- run examples/length_function_values.dso --experimental-functions
cargo run -- run examples/spidercam_functions.dso --experimental-functions --spidercam
cargo run -- run examples/trim_function_values.dso --experimental-functions
cargo run -- run examples/to_string_function_values.dso --experimental-functions
cargo run -- run examples/replace_function_values.dso --experimental-functions
cargo run -- run examples/substring_function_values.dso --experimental-functions
cargo run -- run examples/text_predicate_function_values.dso --experimental-functions
cargo run -- run ../drunkspider-prototype/examples/normalize_nfc.dso --experimental-functions
cargo run -- run examples/numeric_conversion_functions.dso --experimental-functions
```

この例は比較値の加算連鎖・比較演算子の連鎖・否定・AND/ORを組み合わせ、
比較結果と `販売できるよ！` を出力します。
比較結果の例は真偽値の保存・コピー・表示と、真偽値/数値の異種型比較を示します。
関数値の例は真偽値の引数・戻り値と、既定値の省略・上書きを示します。
条件関数の例は関数結果の否定を含む `if` 条件を示します。
比較条件関数の例は、比較式全体を括弧で囲んだときの片側呼び出しを示します。
共通ワークフローの例では、比較連鎖の関数呼び出しを左から右へ評価し、偽になった後を短絡します。
比較returnの例は、比較・否定・括弧付き比較を真偽値として返す関数を示します。
return呼び出しの例は、別関数の数値・真偽値の戻り値を直接返す形式と、真偽値の否定を示します。
非戻り値関数の例は、値なしの `[return]` と `[end]` の両方で呼び出し元へ戻る形式を示します。
文字列関数の例は、文字列の既定値・連結・戻り値と、`"true"` / `"42"` を真偽値・数値と区別することを示します。

### 実験的な行入力箱

`--experimental-functions` では `[eat 🪰 as food]` と `[eat fly as food]` を使えます。
`input`・`done` の出口をそれぞれ1本、別の辺から接続してください。入力行は改行を除いて文字列として保存します。
空行は有効な空文字列、EOFは `done` 側への分岐です。改行のない最終行も有効で、EOF後は入力を待たずに `done` へ進みます。
標準入力から直接読むか、`--input-file` でUTF-8入力ファイルを指定できます。

```sh
cargo run -- run examples/input_functions.dso --experimental-functions
cargo run -- run examples/input_functions.dso --experimental-functions \
  --input-file examples/input_food.txt
cargo run -- run examples/input_predicate.dso --experimental-functions \
  --input-file examples/input_food.txt --spidercam-step
```

`--input-file` は `run --experimental-functions` 専用です。ファイルの読み込み失敗や不正なUTF-8は明示的なエラーになります。
入力箱のあるプログラムを `--spidercam-step` で実行するときは、操作用の標準入力と分離するため `--input-file` が必要です。
関数マップとSpiderCamを併用できます。実行中の関数名・元ファイルの位置・変数を表示し、
一歩送りでは関数の入口とreturn箱でも待ちます。関数内の `[end]` は追加入力なしで復帰し、
`finished` はメインの正常終了時だけ表示します。関数内に入力箱があるプログラムを
`--spidercam-step` で実行するときも、プログラム入力と操作入力を分離するため
`--input-file` が必要です。`input_functions.dso` は2行の入力を3回読み、最後にEOFの分岐も実行します。
関数内のローカル入力箱も利用できます。
`[eat 🪰 as web food]` / `[eat fly as web food]` は共有スコープへ入力を保存し、
EOFでは共有先を更新せず直前の値を維持します。関数内の `[web name = ...]` /
`[🕸 name = ...]` は共有スコープへ値を代入し、右辺で同名の引数があっても共有値を読みます。
式・条件・関数戻り値の代入例は `shared_function_assignments.dso` を参照してください。
`[local name = ...]` は関数またはメイン処理内のローカル値を初期化し、同名の共有値を隠します。
初期値は箱へ到達するたび評価され、ローカル値が未設定の最初の初期化では同名の共有値を参照できます。
通常代入や入力先も、そのマップに `local name` 宣言があればローカル値を更新します。
式・条件・関数戻り値のローカル代入例は `local_function_assignments.dso` を参照してください。
文字列長の例は、Unicodeコードポイント数、関数の引数・戻り値、比較、結果を捨てる呼び出しを示します。
SpiderCam例は、既定引数を含むネストした関数呼び出しを、関数名・変数付きの連続フレームで観察します。
trimの例は、Unicode空白の除去、関数の戻り値、対象外の空白や結合文字の保持を示します。
toStringの例は、整数・真偽値・文字列の変換、文字列型の保持、連結と関数からの直接returnを示します。
replaceの例は、複数一致・重ならない置換・空のreplacement・入力値の保持を示します。
substringの例は、半開区間・大きな添字の丸め・Unicodeコードポイント単位の切り出しを示します。
文字列判定・検索の例は、contains/starts/ends、最初・最後の検索、Unicode位置、
一致なし、関数の戻り値を示します。
数値変換の例は、正負の数値、変換可否、34桁の境界、関数戻り値を示します。

```text
[☕ = 0]
function add(left, right) returns
[function start]→[return left + (right + 1)]

function inspect(count) returns
[function start]→[chirp(count)]→[chirp(web count)]→[return web count + count]

[start]→[web count = 10]→[chirp(1 + (2 + 3))]→[answer = add(20 + (1 + 1), 18 + 1)]→[chirp(answer)]→[chirp(add(20, 22))]→[answer = inspect(web count + 10)]→[chirp(answer)]→[chirp(web count)]→[end]
```

```sh
cargo run -- check examples/numeric_functions.dso --experimental-functions
cargo run -- map examples/numeric_functions.dso --experimental-functions
cargo run -- run examples/numeric_functions.dso --experimental-functions
cargo run -- run examples/default_function_arguments.dso --experimental-functions
cargo run -- run ../drunkspider-prototype/examples/builtin_function_defaults.dso --experimental-functions
cargo run -- run ../drunkspider-prototype/examples/function_call_defaults.dso --experimental-functions
cargo run -- run ../drunkspider-prototype/examples/function_value_expressions.dso --experimental-functions
cargo run -- run ../drunkspider-prototype/examples/function_workflow.dso --experimental-functions
cargo run -- run examples/automatic_local_functions.dso --experimental-functions
```

既定値ではユーザー定義関数を式全体として直接呼び出せるほか、
加算式の項や値返し組み込み関数の引数にも埋め込めます。
省略時だけ評価し、引数・加算項・組み込み引数は左から順に一度ずつ実行します。
比較演算子の連鎖では比較値式にも関数呼び出しを埋め込めます。
論理式のオペランドとして真偽値関数を呼び出し、比較連鎖内の呼び出しと組み合わせる構文に対応します。
関数内の通常代入先は、引数・明示ローカル・共有名を除き、
呼び出しごとの自動ローカルになります。メインの通常代入先・入力先や、全マップの明示共有参照・代入先は
共有名として事前に収集され、その名前への関数内通常代入は共有値を更新します。
この収集は未使用関数や到達不能箱も含めて行います。
関数呼び出しは☕を消費しません。再帰を含む最大呼び出し深度は256です。
フラグを付けない既存CLIの動作は変わりません。

現在の実装上の配慮として、箱の接続先は読み取り順に並んだ箱から二分探索し、
大きなマップでの全件走査を避けます。到達可能性は箱番号に対応する配列で記録します。
未接続の線も位置順に一度並べてから検出し、接続済みの線を除いた各まとまりを
先頭位置順に診断します。横矢印の前後のASCII空白は元のUTF-8上で探索し、
コードポイント位置を維持するため、接続探索用に行全体を文字配列へ展開しません。
マップの読み取り時にも連続するASCII空白をまとめて処理し、大きなコメント行や
長い横の道の一時メモリを抑えます。

診断の印はUnicodeコードポイント位置を保ちつつ、元の行を分割して描画します。
複数のコンパイルエラーは順に出力し、全診断の表示文字列を一度に保持しません。
出力に失敗すれば終了コード1で停止し、標準エラーが使えない場合はそれ以上の詳細を
表示できません。診断ごとに元の行全体を表示するため、長い行に大量のエラーがある場合は
出力量が大きくなります。

診断などの互換性の差は今後も確認・改善します。速度や互換性の保証はまだできません。

## 無効なUTF-8入力

ソースファイルに無効なUTF-8が含まれる場合は、ファイル全体のバイト位置に加えて行、行内のバイト列、不正バイトを診断します。プログラムは実行せず、終了コードは2です。
