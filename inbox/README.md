# inbox/ — 手動取り込みの置き場

ここにファイルを置くと、次の `mlc step1` 実行（毎日 06:12 JST の定期実行を含む）で
uuid の重複を除いて `data/games.jsonl` に取り込まれる。

対応形式:
- `.txt` / `.md`: 中身は自由形式でよい。牌譜URLでも uuid だけでも、文章に混ざっていても、
  uuid の形をした文字列を全部拾う（重複は自動で除く）。
  例: `https://game.mahjongsoul.com/?paipu=251208-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx_a82342223`
- `.json` / `.jsonl`: オブジェクトの配列。各要素に `uuid`（または `id` / `paipu_url`）があるもの。

一番簡単なのは、このチャットに牌譜URLを貼ること。取り込んで push までやる。
