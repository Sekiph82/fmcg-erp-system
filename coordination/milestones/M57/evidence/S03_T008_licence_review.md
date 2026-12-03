# M57.S03.T008 load solver: licence and suitability review (2026-12-03)

Candidate: PackingSolver (https://github.com/fontanf/packingsolver), pinned commit `4a32807d5c2fbca3386d0f36afadf59be28ca7cd`
(the repository's moving tag `latest`; last numbered release v1.1.0 of 2023-08-20 is older than the Python bindings used here).

## Licences (read from each pinned repository's LICENSE file, public GitHub, 2026-12-03)

| component (pinned ref) | commit | licence | in the build used |
|---|---|---|---|
| fontanf/packingsolver 4a32807 | 4a32807d5c2fbca3386d0f36afadf59be28ca7cd | MIT License | yes |
| fontanf/optimizationtools f42032f / e086ec4 / 7ec13db | f42032fe.. / e086ec4c.. / 7ec13db9.. | MIT License | yes |
| fontanf/treesearchsolver b725442 / 8cf4a17 | b7254420.. / 8cf4a179.. | MIT License | yes |
| fontanf/columngenerationsolver f24f255 | f24f2556.. | MIT License | yes |
| fontanf/mathoptsolverscmake 70f9392 | 70f93928.. | MIT License | yes |
| fontanf/knapsacksolver af3ed68 | af3ed689.. | MIT License | yes |
| fontanf/shape 8418361 | 84183616.. | MIT License | yes |
| fontanf/localsearchsolver 237395a | 237395a1.. | MIT License | yes |
| fontanf/subsetsumsolver 7c9576a | 7c9576ac.. | MIT License | yes |
| fontanf/multiplechoicesubsetsumsolver 68a23a3 | 68a23a3c.. | MIT License | yes |
| ERGO-Code/HiGHS v1.13.1 / v1.16.0 / v1.7.2 | 1d267d97.. / f3f113d2.. / 5ce7a275.. | MIT License (LICENSE.txt) | yes (LP solver) |
| nlohmann/json v3.11.3 | 9cca280a.. | MIT License (LICENSE.MIT) | yes |
| Boost 1.84.0 | tarball | Boost Software License 1.0 | build/test targets only |
| googletest 03597a0, nanobind v3.1.0 | | BSD 3-clause form | test only / Python bindings (build time) |
| COIN-OR CLP 1.17.8 (+CoinUtils, Osi) | | EPL-2.0 (weak copyleft) | NOT in the build: the Python build turns CLP off and uses HiGHS |
| Knitro, SCIP, CPLEX, Gurobi, Xpress | | commercial / ZIB | NOT in the build (options off) |

Raw check output (first line of each LICENSE at the pinned commit): see `S03_T008_tests.txt`.

Verified in the built image (`services/load-optimizer/Dockerfile`, wheel built from the pinned commit): the extension
`_packingsolver.abi3.so` links only libc/libstdc++/libm/libgcc; it contains HiGHS symbols (`HighsLp`) and no CLP symbol
(`ClpSimplex` absent); no CLP/COIN package is installed. Conclusion: the shipped dependency tree is MIT (+ BSL-1.0/BSD at build
time only): permissive, no copyleft, no commercial component. Obligation: keep the MIT notices with the image (the wheel carries
them; the SBOM lists the package).

## Suitability
- Problem type `box`: containers, pallets, parcels (bins with max weight; items with weight, allowed rotations, max weight above
  = stacking strength). `boxstacks` adds truck loading with axle limits (middle/rear) and stackability; not wired yet (needs
  vehicle axle data the ERP fleet register does not hold).
- Not modelled by the service: centre of gravity / front axle, load sequence by drop (unloading order), pallet overhang. The ERP
  keeps WMS, picking, dispatch and the load decision: the solver only proposes a plan that a person accepts.
- Runtime: one stateless HTTP service (`services/load-optimizer`), no network access, CPU-bound with a per-request time limit
  (1-60 s) and input caps (50 bin types, 200 item types, 5,000 copies).
