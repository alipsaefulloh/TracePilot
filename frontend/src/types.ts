export type TraceMode = "COLOR" | "MONO";

export interface AppSettings {
  api_keys: string[];
  illustrator_exe: string;
  illustrator_valid: boolean;
  trace_mode: TraceMode;
}

export interface QueueStatus {
  raw_files: string[];
  eps_files: string[];
  is_processing: boolean;
}

export interface AssetItem {
  Filename: string;
  Title: string;
  Keywords: string;
  Category: number;
  Releases: string;
  eps_exists: boolean;
}

export interface StreamEvent {
  type: "stage" | "log" | "progress" | "item_done" | "complete" | "error";
  stage?: "quantize" | "trace" | "metadata";
  progress?: number;
  message: string;
  item?: Omit<AssetItem, "eps_exists">;
}