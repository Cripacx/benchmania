/**
 * The entry point for AI agents at /llms.txt (https://llmstxt.org): written by `publish` from the dataset
 * (core/benchcore/report.py) and served byte for byte. `npm run verify` checks that and every link in it.
 */
import type { APIRoute } from 'astro';
import { agentFile } from '../lib/dataset';

export const GET: APIRoute = () => new Response(agentFile('llms.txt'), { headers: { 'Content-Type': 'text/plain; charset=utf-8' } });
