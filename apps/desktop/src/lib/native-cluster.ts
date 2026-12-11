import { modelDisplayParts } from '@/lib/model-status-label'

/**
 * NativeCluster runs Hermes on a group's own Macs (its browser bridge sets
 * `nativeCluster`): every model call goes to the group's models, which the
 * model menus list as one provider. What would add a model or a provider of
 * another kind (a typed model id, an API key, a hosted sign-in for inference)
 * has nothing to reach there, so those affordances hide. Read once: a launch
 * fact.
 */
export const onNativeCluster = (): boolean =>
  typeof window !== 'undefined' && window.hermesDesktop?.nativeCluster === true

/** A connector's logo on NativeCluster, from Hermes's own server (the bridge's connectorLogoUrl,
 *  nc_main.py): NativeCluster's window showed a broken picture for every logo the page asked
 *  Composio for. Undefined elsewhere. */
export const nativeClusterConnectorLogo = (slug: string): string | undefined =>
  typeof window === 'undefined' ? undefined : window.hermesDesktop?.connectorLogoUrl?.(slug)

/** NativeCluster's tasks (the app's manifest): a model value that names one
 *  alone, `agent` or `assist`, is the group's best for it, which NativeCluster
 *  picks on its Macs; `<task>/<model>` is a person's pick of one of the
 *  group's models (hermes_cli/nativecluster_models.py). */
const NATIVE_CLUSTER_TASKS = new Set(['agent', 'assist'])

/** How Hermes's settings name one of the group's models: by its name, as the
 *  composer's model menu does (`agent/gemma4:31b-q8` is "Gemma4:31B" with a
 *  "Q8" tag), and the task alone as the best one there is. */
export function nativeClusterModelParts(model: string): { name: string; tag: string } {
  if (NATIVE_CLUSTER_TASKS.has(model.trim())) {
    return { name: 'Best available', tag: '' }
  }

  return modelDisplayParts(model)
}

export function nativeClusterModelName(model: string): string {
  const { name, tag } = nativeClusterModelParts(model)

  return tag ? `${name} ${tag}` : name
}

/** A model's name as a settings row shows it: on NativeCluster the group's words for it
 *  ("agent" is Best available), elsewhere the model id as Hermes gives it. */
export function shownModelName(model: string): string {
  return model && onNativeCluster() ? nativeClusterModelName(model) : model
}

/** NativeCluster's words for Hermes's first screen, where Hermes would ask
 *  for a model provider: its models are the group's, so the one account it
 *  offers is Nous's, for the connectors (Gmail, Calendar, Slack) and the
 *  rest of Nous's tools. */
export const NATIVE_CLUSTER_COPY = {
  headerDesc:
    'Sign in with your Nous account: Hermes’s connectors to your apps come with it. Hermes thinks on your office’s computers either way.',
  featuredPitch: 'Hermes’s connectors to your apps, like Slack, Notion and Linear',
  signInLater: 'Nous can’t be reached now: I’ll sign in later',
  // A routine's facts (app/routines/routine-detail.tsx): where it runs.
  jobRuns: 'Runs'
}

/** What the window says while a message is on its way to Hermes and Hermes
 *  has not yet said it has it (use-prompt-actions/nativecluster-delivery.ts). */
export const NATIVE_CLUSTER_SEND = {
  sending: 'Sending…',
  busy: 'Sending… Hermes is busy and takes your message as soon as it can.',
  reconnecting: 'Reconnecting to NativeCluster… (retrying)',
  reconnectingBody: 'Your message is kept, and sent again until Hermes has it.',
  retryNow: 'Retry now',
  // A message Hermes had not yet taken when the window closed or reloaded, offered back.
  restore: 'Restore unsent message'
}

/** The provider's name in Hermes's error cards: the group's models are
 *  NativeCluster's, never "the AI service". */
export const NATIVE_CLUSTER_PROVIDER = 'NativeCluster'

/** A failure Hermes words as a rejected sign-in (its `auth` layer) on
 *  NativeCluster, where a person signs in to no model provider: NativeCluster
 *  answers Hermes for them, so such a failure is Hermes's, never the person's
 *  credentials (Hermes 0.22.9 said "The AI service rejected your sign-in" for
 *  a route it had lost itself, 2026-11-13). */
export const NATIVE_CLUSTER_ROUTE_FAILURE = {
  title: 'Hermes couldn’t reach your group’s models',
  body: 'Nothing was sent to NativeCluster. Send your message again; if it fails again, start a new session, and tell an administrator if that fails too.'
}
