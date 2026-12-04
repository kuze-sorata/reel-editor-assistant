# reel-editor-assistant

Instagram リール制作で面倒になりやすい字幕作業を減らすための動画字幕支援ツール。

主な目的は、ユーザーが手動でカットした縦動画に対して、CapCut Desktop に読み込める字幕素材を作ること。

- 日本語音声を文字起こしする
- Codex と相談しながら日本語文字起こしを補正する
- CapCut Desktop で編集できる日本語SRTを作る
- ショート動画向きの短い英語字幕作成を支援する
- CapCut Desktop で編集できる英語SRTを作る

カット、画像オーバーレイ、BGM、効果音、字幕装飾、最終テンポ調整は CapCut Desktop で行う。

## MVP scope

- iPhone 縦動画（`.mov` / `.mp4`）を入力する
- ユーザーが手動カットした動画を前提に処理する
- Google Speech-to-Text で時間情報付きの日本語文字起こしを出力する
- Codex と相談しながら日本語文字起こしを補正する
- 日本語字幕SRTと英語字幕SRTを作成する
- 確認用として、必要な場合だけ英語字幕焼き込み動画を出力する

## Requirements

- Python 3.11+
- `ffmpeg` / `ffprobe`
- Google Cloud Speech-to-Text API
- Google Cloud Application Default Credentials

認証情報やサービスアカウントJSONなどの秘密情報はGitに含めない。

## Setup

このリポジトリでは [uv](https://docs.astral.sh/uv/) で `.venv` を管理する。

```powershell
uv sync
```

Google Speech-to-Text を使う場合:

```powershell
uv sync --extra google
```

テストを実行する場合:

```powershell
uv run --extra google pytest
```

Google Cloud の認証は Application Default Credentials を使う。通常は `gcloud auth application-default login` 済みであれば、標準の認証ファイルを自動検出する。Codex実行時に認証が見つからない場合は、次の環境変数で明示する。

```powershell
$env:GOOGLE_APPLICATION_CREDENTIALS="$env:APPDATA\gcloud\application_default_credentials.json"
```

## Codex Workflow

このプロジェクトは、ユーザーが毎回CLIを直接叩くというより、`inputs/` に動画を置いて Codex に自然言語で依頼する運用を想定する。

例:

```text
inputs に入れた動画をいつも通り処理して。
まず文字起こしまで実行して、英語字幕案は一緒に確認したい。
```

Codex は内部で以下のコマンドを使う。

初回の文字起こしまで:

```powershell
.\.venv\Scripts\python.exe -m reel_editor --config config.example.toml process inputs\clip1.mov --no-cut --transcript-only
```

このコマンドはカット済み動画の時間軸のまま `outputs\clip1\transcript_ja.txt` を作る。Codex が日本語文字起こしを読み、文脈に合わせて補正し、日本語字幕案と英語字幕案を保存する。

字幕txtからSRTを再生成:

```powershell
.\.venv\Scripts\python.exe -m reel_editor --config config.example.toml make-srt outputs\clip1\subtitles_en.txt --video inputs\clip1.mov
```

日本語字幕は発話に近い短めのタイミング、英語字幕は読ませるために少し長めのタイミングで生成する。`make-srt` は `subtitles_ja.txt` / `subtitles_en.txt` のファイル名から自動判定する。明示したい場合は `--timing-profile ja` または `--timing-profile en` を付ける。

現在の本命運用では、日本語字幕のタイミングは `subtitles_ja.txt` から推測しない。Google Speech-to-Text の word time offsets から `metadata/subtitles_ja_draft.srt` を先に作り、その時間コードを固定したまま本文だけを補正して `metadata/subtitles_ja.srt` を作る。

下書きSRTの時間を使って、日本語本文だけ差し替える場合:

```powershell
.\.venv\Scripts\python.exe -m reel_editor --config config.example.toml make-srt outputs\clip1\subtitles_ja.txt --timed-srt outputs\clip1\metadata\subtitles_ja_draft.srt --output outputs\clip1\metadata\subtitles_ja.srt
```

保存済みの単語時刻から日本語下書きSRTを作り直す場合:

```powershell
.\.venv\Scripts\python.exe -m reel_editor --config config.example.toml make-ja-draft-srt --transcript-json outputs\clip1\metadata\transcript_ja.json --output outputs\clip1\metadata\subtitles_ja_draft.srt
```

`--timed-srt` を使うときは、本文の行数を下書きSRTの字幕数にそろえる。行数が異なる場合は警告が出る。

SRTを検証する場合:

```powershell
.\.venv\Scripts\python.exe -m reel_editor --config config.example.toml validate-srt outputs\clip1\metadata\subtitles_ja.srt
```

表示時間の基準はファイル名から選ぶ。`_ja` を含む場合は日本語向け（0.4〜5.5秒）、それ以外は英語向け（1.2〜5.5秒）で、`--timing-profile ja` / `en` でも指定できる。

焼き込み動画を確認用に作る場合:

```powershell
.\.venv\Scripts\python.exe -m reel_editor --config config.example.toml burn-subtitles inputs\clip1.mov outputs\clip1\metadata\subtitles_en.srt --output outputs\clip1\original_en_sub.mp4
```

字幕修正時は `outputs\clip1\subtitles_ja.txt` や `outputs\clip1\subtitles_en.txt` だけを直し、SRTを再生成する。Google Speech-to-Textを再実行しないため、無料枠を無駄に消費しにくい。

日本語字幕については、`metadata/subtitles_ja_draft.srt` の時刻が正解の土台になる。Codex は時刻行を変更せず、字幕本文だけを直す。

自動カットは任意機能として扱う。通常運用では、ユーザーが CapCut などで手動カットした動画を `inputs/` に置き、`--no-cut` で字幕生成だけを行う。

## CLI Usage

一括で最後まで処理する場合:

```powershell
.\.venv\Scripts\python.exe -m reel_editor process inputs\clip1.mov
```

ただし、標準設定では英語字幕の内容は自動生成しない。`process` 後に `subtitles_ja.txt` / `subtitles_en.txt` をCodexが作成・編集し、SRTを生成する。

入力フォルダを処理する場合:

```powershell
.\.venv\Scripts\python.exe -m reel_editor process inputs\
```

設定ファイルを指定する場合:

```powershell
.\.venv\Scripts\python.exe -m reel_editor --config config.example.toml process inputs\clip1.mov
```

文字起こし済みテキストを使って、Google Speech-to-Textを再実行しない場合:

```powershell
.\.venv\Scripts\python.exe -m reel_editor process inputs\clip1.mov --transcript-file transcript.txt
```

`process` は、文字起こしや字幕のファイルがすでにある場合、何も書き換えずに停止する。置き換える場合は `--overwrite` を付ける。

- `--overwrite` を付けると Google Speech-to-Text を再実行し、文字起こしと下書きSRTを置き換える
- `--transcript-file` と併用すると、本文だけを差し替えて保存済みの単語時刻を引き継ぐ（動画とカット設定が同じ場合に使う）
- 標準の `manual` 設定では、編集済みの `subtitles_en.txt` を引き継ぎ、`subtitles_en.srt` を作り直す。手で調整したSRTの時刻は置き換わる

想定出力:

```text
outputs/
  clip1/
    cut.mp4                  # optional: 自動カット使用時
    cut_en_sub.mp4           # optional: 自動カット + 焼き込み使用時
    original_en_sub.mp4      # optional: 確認用焼き込み動画
    original_en_sub_soft.mp4 # optional: 焼き込み失敗時の保険
    transcript_ja.txt
    subtitles_ja.txt
    subtitles_en.txt
    metadata/
      transcript_ja.json
      subtitles_ja_draft.srt
      subtitles_ja.srt
      subtitles_en.srt
      subtitle_plan_ja_draft.json
      subtitle_plan_ja.json      # make-srt（日本語）
      subtitle_plan_en.json      # make-srt（英語）
      subtitle_plan.json         # process
      subtitles_review.md
      cut_log.json
      report.md
```

CapCut Desktop に読み込む基本ファイルは、入力動画そのものと `metadata/subtitles_ja.srt` / `metadata/subtitles_en.srt`。SRTを読み込むことで、CapCut上で字幕をテキストレイヤーとして編集・装飾できる運用を前提にする。

`metadata/subtitles_ja.srt` は日本語音声に追従しやすい短めの表示時間にする。`metadata/subtitles_en.srt` は、英語だけを読む人が意味を追いやすいように、発話区間より少しゆるく表示する。

`metadata/subtitles_ja_draft.srt` はGoogleの単語時刻から作る日本語字幕の下書き。`metadata/subtitles_ja.srt` は、その時間コードを保持したまま本文だけ補正した本命ファイル。

`original_en_sub.mp4` は確認用の焼き込み動画。焼き込み字幕はCapCut上で文字として編集できないため、本命素材ではなく確認用として扱う。動画によっては、ffmpeg で英語字幕を焼き込む再エンコード時に後半の映像や音声が壊れることがある。その場合は自動で `original_en_sub_soft.mp4` のような保険ファイルを作る。これは元動画を再エンコードせずに字幕トラックだけを追加する形式なので、動画の長さを保ちやすい。ただし、環境によっては字幕が常時表示されないことがある。

`transcript_ja.txt` は読みやすい全文テキスト、`metadata/transcript_ja.json` は単語ごとの開始/終了時刻と発話区間を含む構造化データ。

`subtitles_ja.txt` と `subtitles_en.txt` はCodexと人間が編集するための字幕テキストで、`metadata/subtitles_ja.srt` と `metadata/subtitles_en.srt` はCapCut Desktopに読み込む字幕ファイル。

`metadata/subtitle_plan.json` は、日本語の発話区間と英語字幕の表示区間を分けて保存する。英語字幕は日本語の細切れ発話に完全同期させず、読みやすい塊として少し長めに表示する。

## Notes

`pyproject.toml` には `whisper` と OpenAI 字幕生成の予備実装が残っているが、現在の本命フローでは使わない。通常運用は Google Speech-to-Text で日本語文字起こしを行い、Codex が誤認識を補正したうえで日本語SRTと英語SRTを作る。

## Documents

- [Requirements](docs/REQUIREMENTS.md)
- [字幕作成ワークフロー](docs/SUBTITLE_WORKFLOW.md)
