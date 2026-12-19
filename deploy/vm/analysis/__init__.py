"""意思決定の問題点分析 (牌効率・押し引き・鳴き判断など)。

dispatch.py が各 decision の candidates の kind 集合を見て、
対応する観点モジュールを複数並行で呼ぶ。各モジュールは
analyze(state, my_seat, decision) -> dict の共通 I/F で結果を返す。
"""
