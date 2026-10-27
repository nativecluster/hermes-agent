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
