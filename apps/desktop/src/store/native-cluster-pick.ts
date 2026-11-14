import { onNativeCluster } from '@/lib/native-cluster'
import { setMainModelAssignment } from '@/store/model-assignment'

/**
 * NativeCluster: a pick in the composer's model menu is its person's model
 * until they pick another or the group stops offering it, across new
 * sessions, closing Hermes and NativeCluster restarting (Pablo, 2026-11-13:
 * "it also doesn't seem to remember our default model"). Hermes keeps a
 * composer pick in the window's own storage, which NativeCluster's window
 * starts empty at every open (its web view keeps nothing), so the pick is
 * saved where Settings → Model saves the main model, the person's own
 * settings; each start keeps it while the group offers it (nc_main.py).
 * Resolves whether it was saved; elsewhere it saves nothing.
 */
export async function keepPickOnNativeCluster(provider: string, model: string): Promise<boolean> {
  if (!onNativeCluster() || !provider || !model) {
    return false
  }

  try {
    await setMainModelAssignment({ model, provider }, undefined, { skipConfirmPrompt: true })

    return true
  } catch {
    // The pick still holds for this window, as a composer pick does elsewhere.
    return false
  }
}
