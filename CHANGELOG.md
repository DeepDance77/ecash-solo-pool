# Änderungen

## 0.1.1
- Node wird aus dem Quelltext ohne jemalloc gebaut: das offizielle arm64-Binary stürzte auf dem Raspberry Pi 5 mit „Unsupported system page size“ ab. Ungetestet.
- Release-Workflow baut die Node nativ je Architektur und erzeugt ein Mehrarchitektur-Manifest.

## 0.1.0
Erste Version von eCash Solo Pool, abgeleitet aus dem Peercoin Solo Pool (Bitcoin ABC 0.34.6, CashAddr, Miner-Fund/Staking-Pflichtoutputs, ohne SegWit/PoS). Per Simulation getestet; **nicht** gegen eine echte eCash-Node.
