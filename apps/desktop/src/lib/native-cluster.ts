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

/** NativeCluster's words for Hermes's first screen, where Hermes would ask
 *  for a model provider: its models are the group's, so the one account it
 *  offers is Nous's, for the connectors (Gmail, Calendar, Slack) and the
 *  rest of Nous's tools. */
export const NATIVE_CLUSTER_COPY = {
  headerDesc:
    'Sign in with your Nous account: Hermes’s connectors to your apps come with it. Hermes thinks on your office’s computers either way.',
  featuredPitch: 'Hermes’s connectors to your apps, like Slack, Notion and Linear',
  signInLater: 'Nous can’t be reached now: I’ll sign in later'
}
