// wrangler bundles *.sh as text (see "rules" in wrangler.jsonc).
declare module "*.sh" {
  const text: string;
  export default text;
}
declare module "*.py" {
  const text: string;
  export default text;
}
declare module "*.md" {
  const text: string;
  export default text;
}
// drive2disk.pyz is bundled as binary data (a "Data" rule in wrangler.jsonc).
declare module "*.pyz" {
  const data: ArrayBuffer;
  export default data;
}
