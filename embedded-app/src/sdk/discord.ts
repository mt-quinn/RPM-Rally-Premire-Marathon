import { DiscordSDK, type User } from '@discord/embedded-app-sdk';

export type Sdk = DiscordSDK;

export async function initDiscordSdk(appId: string): Promise<DiscordSDK> {
  const sdk = new DiscordSDK(appId);
  await sdk.ready();
  return sdk;
}

export async function getInstanceId(sdk: DiscordSDK): Promise<string | null> {
  try {
    const res = await sdk.commands.getInstanceId();
    return res?.instance_id ?? null;
  } catch {
    return null;
  }
}

export async function getInstanceConnectedUsers(sdk: DiscordSDK): Promise<User[]> {
  try {
    const res = await sdk.commands.getInstanceConnectedUsers();
    return res?.users ?? [];
  } catch {
    return [];
  }
}


