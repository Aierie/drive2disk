// The production Worker: the service with no extensions. The test build is src/dev/index.ts.
// The class keeps the name SpikeD: the deployed Durable Object's storage is bound to it (wrangler.jsonc).
import { Service, createWorker } from "./service";

export class SpikeD extends Service {}

export default createWorker();
