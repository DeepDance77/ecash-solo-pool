// Beispielantworten, erzeugt vom ECHTEN Backend (scripts/dump_fixtures.py). Keine von Hand erfundenen Daten.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { Block, BlockDetail, BlocksResponse, ConnectionInfo, DiagnosticStats, DifficultyView, Miner, MinersResponse, NodeInfo, Overview, PayoutResponse, PoolInfo, SettingsResponse, ShareDetail, SharesResponse } from "../src/lib/types.ts";

// Die Tests laufen immer im Projektordner (npm test), gebuendelt liegt der Code aber im Build-Ordner: daher relativ zum Arbeitsverzeichnis.
function load<T>(name: string): T {
  return JSON.parse(readFileSync(join(process.cwd(), "tests", "fixtures", `${name}.json`), "utf8")) as T;
}
export const fx = {
  overview: () => load<Overview>("overview"), node: () => load<NodeInfo>("node"), pool: () => load<PoolInfo>("pool"),
  miners: () => load<MinersResponse>("miners"), minerDetail: () => load<Miner>("miner_detail"), blocks: () => load<BlocksResponse>("blocks"),
  blockDetail: () => load<BlockDetail>("block_detail"), settings: () => load<SettingsResponse>("settings"), payout: () => load<PayoutResponse>("payout"),
  connection: () => load<ConnectionInfo>("connection"), shares: () => load<SharesResponse>("shares"), shareDetail: () => load<ShareDetail>("share_detail"),
  diagnostics: () => load<DiagnosticStats>("diagnostics"), difficulty: () => load<DifficultyView>("difficulty"),
};
export type { Block };
