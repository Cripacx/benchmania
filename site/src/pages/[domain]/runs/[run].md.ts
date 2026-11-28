/**
 * Every published run as Markdown for AI agents at /<domain>/runs/<run>.md, written by `publish`
 * (core/benchcore/report.py) and served byte for byte.
 */
import type { APIRoute, GetStaticPaths } from 'astro';
import { agentFile, allDomains } from '../../../lib/dataset';

export const getStaticPaths = (() =>
  allDomains().flatMap((d) => d.runs.map((r) => ({ params: { domain: d.domain.id, run: r.id } })))) satisfies GetStaticPaths;

export const GET: APIRoute = ({ params }) =>
  new Response(agentFile(`${params.domain}/runs/${params.run}.md`), { headers: { 'Content-Type': 'text/markdown; charset=utf-8' } });
