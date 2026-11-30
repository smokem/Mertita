"""Initial numeric thresholds for the Memory Gateway.

Plan section 7 and the HTML budgets it cites. Later slices read these
constants. They are not hard-coded anywhere else.
"""

# memory_search result budget. HTML section 9. Plan section 7.
CONTEXT_BUDGET_DEFAULT_TOKENS = 1500
CONTEXT_BUDGET_MAX_TOKENS = 4000

# Structural chunk size, heading and paragraph aligned. HTML section 4.
CHUNK_MIN_TOKENS = 300
CHUNK_MAX_TOKENS = 800

# Near-duplicates above this similarity are dropped after fusion. HTML section 9.
DEDUP_SIMILARITY = 0.92

# Bounded level-3 loop. HTML section 5. Plan section 7.
LEVEL3_MAX_ITERATIONS = 4
LEVEL3_TIMEOUT_SECONDS = 60

# memory_explore neighborhood. HTML section 6.
EXPLORE_DEPTH_DEFAULT = 1
EXPLORE_DEPTH_MAX = 2

# Target share of searches by router level. HTML section 5.
LEVEL1_SHARE_MIN = 0.6
LEVEL1_SHARE_MAX = 0.7
LEVEL2_SHARE_MIN = 0.2
LEVEL2_SHARE_MAX = 0.25
LEVEL3_SHARE_MIN = 0.1
LEVEL3_SHARE_MAX = 0.15

# Latency budgets. HTML section 5. Level 2 is the 1–2 s band.
LEVEL1_LATENCY_MAX_MS = 500
LEVEL2_LATENCY_MIN_MS = 1000
LEVEL2_LATENCY_MAX_MS = 2000

# Cheap classifier call, used only when rules are undecided. HTML section 5.
CLASSIFIER_MAX_TOKENS = 100
