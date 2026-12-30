import { clerkMiddleware, createRouteMatcher } from '@clerk/nextjs/server'
import { NextResponse } from 'next/server'

// /api/* is proxied to FastAPI, which verifies the bearer token itself. Leaving
// it public means an expired session gets the backend's 401 JSON (which
// lib/api.ts handles) instead of a 307 to the login page's HTML.
const isPublic = createRouteMatcher([
  '/',
  '/login(.*)',
  '/signup(.*)',
  '/auth/(.*)',
  '/api/(.*)',
  // Agents look for sign-in documents under several names. The ones we don't have must
  // be a plain 404, not a redirect to the login page.
  '/.well-known/oauth-(.*)',
  '/.well-known/openid-(.*)',
])
const isAuthPage = createRouteMatcher(['/login(.*)', '/signup(.*)'])

export default clerkMiddleware(async (auth, req) => {
  const { userId } = await auth()
  if (userId && isAuthPage(req)) return NextResponse.redirect(new URL('/brands', req.url))
  if (!isPublic(req)) await auth.protect()
})

// Agents sign in with their own tokens, which FastAPI checks. Clerk must not even see
// these paths: it could answer with a redirect, which an Agent can't follow. Skip only
// what next.config.mjs passes to FastAPI: /mcp/keys, say, is a brand page.
export const config = {
  matcher: [
    '/((?!mcp$|\\.well-known/oauth-protected-resource(?:/|$)|_next/static|_next/image|favicon.ico|.*\\.(?:svg|png|jpg|jpeg|gif|webp)$).*)',
  ],
}
