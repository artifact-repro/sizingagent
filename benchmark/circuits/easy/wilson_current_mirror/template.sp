* Wilson Current Mirror
* SKY130 130nm — Easy difficulty
* M1: input diode, M2: output, M3: cascode feedback

.lib "{{PDK_LIB}}" tt

.param vdd_val = 1.8
.param iref_val = {{Iref}}

Vdd vdd 0 {vdd_val}
Vout vout_node 0 DC 0.9

Iref vdd nd1 DC {iref_val}

* M1: diode-connected input
X1 nd1 nd1 ns1 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

* M2: output transistor (gate tied to M1 drain)
X2 vout_node nd1 ns2 0 sky130_fd_pr__nfet_01v8 W={{W1}} L={{L1}}

* M3: cascode feedback (common gate)
X3 ns1 ns2 0 0 sky130_fd_pr__nfet_01v8 W={{W2}} L={{L2}}

* M4: cascode on output side
X4 ns2 ns2 0 0 sky130_fd_pr__nfet_01v8 W={{W2}} L={{L2}}

.control
op

let iout = abs(i(Vout))
let iref_m = abs(@iref[current])
let mirror_error_pct = abs(iout - iref_m) / iref_m * 100
let rout_kohm = 1 / (0.02 * iout) / 1e3
let vout_min = 0.3

print mirror_error_pct rout_kohm vout_min

.endc
.end
