// Position, notifications sur le telephone, attestation de l'appareil.
import * as Location from 'expo-location';
import * as Notifications from 'expo-notifications';
import * as Device from 'expo-device';
import Constants from 'expo-constants';
import * as SecureStore from 'expo-secure-store';
import * as AppIntegrity from '@expo/app-integrity';
import { Platform } from 'react-native';

export async function getPosition() {
  const { status } = await Location.requestForegroundPermissionsAsync();
  if (status !== 'granted') return null;
  try {
    const p = await Location.getCurrentPositionAsync({ accuracy: Location.Accuracy.High });
    // Android signale les positions simulees (applications de « faux GPS »)
    if (p.mocked) return { ...p.coords, mocked: true };
    return p.coords;
  } catch (e) {
    const last = await Location.getLastKnownPositionAsync({ maxAge: 60000 });
    return last ? last.coords : null;
  }
}

Notifications.setNotificationHandler({
  handleNotification: async () => ({ shouldShowBanner: true, shouldShowList: true, shouldPlaySound: true, shouldSetBadge: true }),
});

export async function registerPush() {
  if (!Device.isDevice) return null;
  if (Platform.OS === 'android') {
    await Notifications.setNotificationChannelAsync('default', { name: 'ChantierVrai', importance: Notifications.AndroidImportance.HIGH });
  }
  let { status } = await Notifications.getPermissionsAsync();
  if (status !== 'granted') ({ status } = await Notifications.requestPermissionsAsync());
  if (status !== 'granted') return null;
  const projectId = Constants.expoConfig && Constants.expoConfig.extra && Constants.expoConfig.extra.eas
    && Constants.expoConfig.extra.eas.projectId;
  if (!projectId) return null;           // renseigne par « eas init »
  const { data } = await Notifications.getExpoPushTokenAsync({ projectId });
  return data;
}

// Attestation de l'appareil : prouve au serveur que la photo vient de la vraie application, sur un vrai telephone.
//   Android : Play Integrity (requete « standard ») ; le defi du serveur est le requestHash.
//   iPhone  : App Attest. Une fois par installation, une cle est creee dans la puce securisee et attestee par Apple
//             (le serveur la verifie et la garde) ; ensuite chaque photo est signee avec cette cle.
// Sans attestation (module indisponible, service Apple/Google injoignable), la preuve part quand meme :
// le serveur la marque « attestation absente » au lieu de la refuser.
const extra = (Constants.expoConfig && Constants.expoConfig.extra) || {};
const IOS_KEY = 'cv_app_attest_key';
const IOS_RETRY = 'cv_app_attest_retry';          // pas de nouvelle tentative d'enregistrement avant cette date
let androidReady = null;

async function iosKey(api) {
  const saved = await SecureStore.getItemAsync(IOS_KEY);
  if (saved) return saved;
  const retry = Number(await SecureStore.getItemAsync(IOS_RETRY)) || 0;
  if (Date.now() < retry) return null;
  const later = () => SecureStore.setItemAsync(IOS_RETRY, String(Date.now() + 24 * 3600 * 1000));
  try {
    const keyId = await AppIntegrity.generateKeyAsync();
    const { nonce } = await api.attestationNonce();
    const attestation = await AppIntegrity.attestKeyAsync(keyId, nonce);
    const r = await api.registerAttestationKey({ key_id: keyId, attestation, nonce });
    if (r && r.status === 'verifiee') {
      await SecureStore.setItemAsync(IOS_KEY, keyId);
      return keyId;
    }
    await later();                 // serveur pas encore configure : on reessaiera demain avec une nouvelle cle
    return null;
  } catch (e) {
    await later();                 // refusee ou service Apple indisponible
    return null;
  }
}

// Retourne { token, keyId } a joindre a la preuve, ou null.
export async function attest(nonce, api) {
  try {
    if (Platform.OS === 'android') {
      const project = extra.playIntegrityCloudProject;
      if (!project) return null;
      if (!androidReady) {
        androidReady = AppIntegrity.prepareIntegrityTokenProviderAsync(String(project)).catch((e) => { androidReady = null; throw e; });
      }
      await androidReady;
      return { token: await AppIntegrity.requestIntegrityCheckAsync(nonce), keyId: null };
    }
    if (Platform.OS === 'ios' && AppIntegrity.isSupported && api) {
      const keyId = await iosKey(api);
      if (!keyId) return null;
      return { token: await AppIntegrity.generateAssertionAsync(keyId, nonce), keyId };
    }
  } catch (e) {
    if (e && String(e.code || e.message).indexOf('PROVIDER_INVALID') >= 0) androidReady = null;
  }
  return null;
}
