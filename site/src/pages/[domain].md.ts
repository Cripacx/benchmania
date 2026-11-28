/**
 * The default run of each domain as Markdown for AI agents at /<domain>.md, written by `publish`
 * (core/benchcore/report.py) and served byte for byte.
 */
import type { APIRoute, GetStaticPaths } from 'astro';
import { agentFile, listDomains } from '../lib/dataset';

export const getStaticPaths = (() => listDomains().map((d) => ({ params: { domain: d.id } }))) satisfies GetStaticPaths;

export const GET: APIRoute = ({ params }) =>
  new Response(agentFile(`${params.domain}.md`), { headers: { 'Content-Type': 'text/markdown; charset=utf-8' } });
