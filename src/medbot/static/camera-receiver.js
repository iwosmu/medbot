import { receiveVideo } from "./panel/voice/receiver.js";

export function openCameraReceiver(callbacks) {
  return receiveVideo("/whep", callbacks);
}
