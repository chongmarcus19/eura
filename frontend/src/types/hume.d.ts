/**
 * Type declarations for the hume SDK.
 * These are minimal stubs — the actual types come from the hume npm package.
 * This file exists so tsc --noEmit passes before npm install.
 */
declare module 'hume' {
  export class HumeClient {
    constructor(options: { apiKey?: string; accessToken?: string });
    empathicVoice: {
      chat: {
        connect(options: { configId?: string }): any;
      };
    };
  }

  export namespace Hume {
    namespace empathicVoice {
      type SubscribeEvent = {
        type: string;
        chat_id?: string;
        chat_group_id?: string;
        data?: string;
        message?: { role?: string; content?: string };
        models?: any;
        [key: string]: any;
      };
      namespace chat {
        type ChatSocket = any;
      }
    }
  }
}
