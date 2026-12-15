# Resultados arquivados — grSim da máquina 192.168.15.16 (rodadas de 2026-12-05)

Cópia de E1a/E1b (N=10) e do resumo consolidado antes de refazer os experimentos no notebook (.13).

Nesses dados o robô anda ~1.15× o comando em todas as velocidades (0.75/1.0/1.5) e freia a ~5.8 m/s²
(o limite do grSim é 4 m/s²). Indício de que o tempo simulado da .16 corria ~15–20% mais rápido que
o relógio real (k = sim/parede > 1). Como o v_meas é medido em tempo de parede, ele saiu inflado
(ex.: F1 com gate, v_cmd = 0.75 → v_meas ≈ 0.86). O grSim do notebook dá k = 0.980 e ganho 1.00.
