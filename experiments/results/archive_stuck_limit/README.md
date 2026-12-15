# Resultados arquivados — E1a/E1b no notebook, antes da correção do limite preso (2026-12-14)

Rodadas N=10 no grSim local (k = sim/parede = 0.980), commit d516b7d.

Bug presente nestes dados: o teto de 0.75 m/s pedido pela árvore de STOP (SetMotionLimit) ficava
preso na volta ao jogo. Os três strategy_node publicam no mesmo /robot_motion_limit, e um tick de
STOP atrasado republicava 0.75 depois que o path follower já tinha limpado o override. Efeito:
E1a config C travada em 0.75 em 19 de 20 fases de jogo; E1b with_gate travado em 0.75 em todos os
blocos F2/F3 (sem gate: 1.5). Corrigido em movement_calculation.cpp (o override só vale em STOP e
BALL_PLACEMENT).
