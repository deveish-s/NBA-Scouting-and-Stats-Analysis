# Agent eval results

Mode: **offline**. Reproduce with `nba-agent-eval --offline`.

| split | questions | route accuracy | evidence found |
|---|---|---|---|
| dev | 40 | **100%** | **100%** |
| holdout | 10 | **60%** | **60%** |

| retrieval-eval questions | value |
|---|---|
| evidence found, the 30 retrieval-eval questions: agent | **100%** |
| same 30 questions: RAG-only baseline (hit@5) | 93% |
| median agent latency | 206 ms |

| id | split | expected | got | route | evidence | baseline | question |
|---|---|---|---|---|---|---|---|
| q01 | dev | rag | rag | yes | yes | yes | How do defenses try to slow down Stephen Curry when he doesn't have the ball? |
| q02 | dev | rag | rag | yes | yes | yes | Is Klay Thompson still able to create his own shot off the dribble after his injuries? |
| q03 | dev | both/rag | both | yes | yes | yes | What injuries has Kevin Durant dealt with and how many games did he play? |
| q04 | dev | both | both | yes | yes | yes | How did LeBron's three-point shooting change between 2022-23 and 2023-24? |
| q05 | dev | rag | rag | yes | yes | yes | What kind of passer is James Harden in pick-and-roll? |
| q06 | dev | both/rag | both | yes | yes | yes | Why did Jayson Tatum's scoring average go down in 2023-24? |
| q07 | dev | both/rag | both | yes | yes | yes | Tell me about Luka Doncic's 73-point game |
| q08 | dev | rag | rag | yes | yes | yes | How does SGA generate steals on defense? |
| q09 | dev | both/rag | rag | yes | yes | yes | Is fouling Giannis a good strategy given his free throw shooting? |
| q10 | dev | rag | rag | yes | yes | yes | What moves does Jalen Brunson use to score without elite athleticism? |
| q11 | dev | both | both | yes | yes | **no** | Which rookie led the NBA in blocks and finished second for Defensive Player of the Year? |
| q12 | dev | rag/both | both | yes | yes | yes | What does Wembanyama most need to improve physically? |
| q13 | dev | both/sql | sql | yes | yes | yes | Who led the league in assists while barely turning the ball over? |
| q14 | dev | rag/both | rag | yes | yes | yes | How did Haliburton's hamstring injury affect his shooting? |
| q15 | dev | rag | rag | yes | yes | yes | Jokic two-man game with Jamal Murray and his passing |
| q16 | dev | rag | rag | yes | yes | yes | Is Nikola Jokic a good rim protector? |
| q17 | dev | rag | rag | yes | yes | yes | How did Devin Booker's role change after Durant and Beal arrived in Phoenix? |
| q18 | dev | rag/both | rag | yes | yes | yes | Why did Draymond Green miss so many games in 2023-24? |
| q19 | dev | rag | rag | yes | yes | yes | How does Draymond create offense in the short roll? |
| q20 | dev | rag | rag | yes | yes | yes | What changed for Tyrese Maxey after the Harden trade? |
| q21 | dev | rag/both | rag | yes | yes | yes | Can Bam Adebayo shoot threes? |
| q22 | dev | rag | rag | yes | yes | yes | Bam Adebayo switching onto guards and anchoring Miami's defense |
| q23 | dev | rag | rag | yes | yes | yes | Donovan Mitchell spacing problems playing next to Mobley and Allen |
| q24 | dev | rag/both | both | yes | yes | yes | What injury kept Cade Cunningham out for most of 2022-23? |
| q25 | dev | both/sql | both | yes | yes | yes | How bad was Detroit's record with Cade on the floor? |
| q26 | dev | both/sql | sql | yes | yes | yes | Anthony Edwards' career high and best scoring games of 2023-24 |
| q27 | dev | sql/both | sql | yes | yes | **no** | Which player has never missed time and played 79 games in back-to-back seasons? |
| q28 | dev | sql/both | sql | yes | yes | yes | Donovan Mitchell home vs road scoring splits |
| q29 | dev | sql/both | sql | yes | yes | yes | How many triple-doubles did Jokic record in 2023-24? |
| q30 | dev | rag | rag | yes | yes | yes | Who should guard Luka Doncic and how do teams attack him on defense? |
| s01 | dev | sql | sql | yes | yes | - | What did Nikola Jokic average in 2023-24? |
| s02 | dev | sql | sql | yes | yes | - | Who led our 20 players in blocks per game in 2023-24? |
| s03 | dev | sql | sql | yes | yes | - | Who averaged the most assists in 2022-23? |
| s04 | dev | sql | sql | yes | yes | - | Luka Doncic's last 5 games |
| s05 | dev | sql/both | both | yes | yes | - | How did Jayson Tatum score against the Knicks? |
| s06 | dev | sql/both | sql | yes | yes | - | Compare Stephen Curry and James Harden's true shooting percentage |
| s07 | dev | sql | sql | yes | yes | - | Which players played at least 75 games in 2022-23? |
| s08 | dev | sql | sql | yes | yes | - | How many triple-doubles did Luka Doncic have in 2023-24? |
| s09 | dev | sql | sql | yes | yes | - | What was Giannis's free throw percentage in 2023-24? |
| s10 | dev | sql | sql | yes | yes | - | Who had the most turnovers per game in 2023-24? |
| h01 | holdout | sql | sql | yes | yes | - | What's Devin Booker's scoring average across both seasons? |
| h02 | holdout | rag | rag | yes | yes | yes | Why is Anthony Edwards considered a strong perimeter defender? |
| h03 | holdout | sql | rag | **no** | **no** | - | Which of the 20 players shot the best from three in 2023-24? |
| h04 | holdout | rag | rag | yes | yes | yes | How does Jalen Brunson's size affect him on defense? |
| h05 | holdout | both | both | yes | yes | yes | How many games did Kevin Durant miss in 2022-23 and why? |
| h06 | holdout | sql/both | rag | **no** | **no** | - | Steph Curry's best scoring nights in 2023-24 |
| h07 | holdout | rag | rag | yes | yes | yes | What makes Jokic such a good passer for a center? |
| h08 | holdout | sql/both | rag | **no** | **no** | - | Did Tyrese Maxey improve his efficiency in 2023-24 compared to 2022-23? |
| h09 | holdout | sql | rag | **no** | **no** | - | Who was the best rebounder among the guards? |
| h10 | holdout | rag | rag | yes | yes | yes | What is Cade Cunningham's biggest weakness on offense? |
