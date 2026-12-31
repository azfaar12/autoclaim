# Does the knowledge graph help?

21 December 2026. `backend/scripts/eval_graph.py` asks the graph 15 questions and compares the answers with the source files. No model is used.

**Graph on: 15 of 15 match the expected answers.**

- **Nine** are compared with a figure or name worked out from the raw files by separate code (only the PDF text extraction is shared): Magna, Kentucky, Explorer, brakes, Escape, 24V954, Joyson, Lincoln and Nexteer.
- **Six** are compared with an answer entered by hand: the Bronco, Mexico, dependence on Ford, Takata, 22V859 and the Kansas City plant.

Only the main figure of each answer is compared. These parts of the table were not checked separately: the 51 and 33 suppliers, the 139 recalls, Magna's 6 Lincoln recalls, the F-150's 289 brake complaints, the 2 Escape investigations that led to a recall, recall 25V165 and the full list of models built in Mexico.

| Question | Answer |
|---|---|
| How many recalls involve Magna? | 18 |
| Which suppliers' parts were recalled on models built in Kentucky? | 51 suppliers in 139 recalls; Magna most, with 11 |
| Where is the Ford Bronco built? | Michigan Assembly Plant, Wayne |
| Which models are built in Mexico? | 6, among them Bronco Sport, Maverick and Mustang Mach-E |
| What do owners complain about most on the Explorer? | Power train: 753 of 2,377 complaints |
| Which models have the most complaints about brakes? | F-150: 289 of 1,681 |
| Which investigations led to recalls of the Escape? | 2 of 7 investigations |
| Which suppliers depend most on Ford? | Dana: 32% of its 2025 sales |
| Who took over Takata? | Joyson Safety Systems, 2018 |
| Which recalls followed up 22V859? | 25V165 and 25V467 |
| Which recalls were caused by the Kansas City Assembly Plant? | 22V621 |
| Who supplied the part in recall 24V954? | Samsung SDI |
| How many recalls about air bags involve Joyson parts? | 5 |
| Which suppliers had parts in Lincoln recalls since 2024? | 33 suppliers in 86 recalls; Magna most, with 6 |
| Which F-150 recalls involve parts from Nexteer? | 2 |

These questions were also used while building the graph, so they do not show how well new wordings are understood.

## Not measured yet

- **Graph off.** The same questions through the general path need model requests. Before this work the database held no plants, suppliers or complaints for it to look up.
- **The written answer.** The wording by the summary model has not been tried live on a graph answer.
