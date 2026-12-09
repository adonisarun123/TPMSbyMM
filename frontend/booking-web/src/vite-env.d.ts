/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_URL?: string;
  readonly VITE_HOSPITAL_NAME?: string; // as patients see it in the header
  readonly VITE_HOSPITAL_NAME_HI?: string; // the Hindi name, if it differs
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
