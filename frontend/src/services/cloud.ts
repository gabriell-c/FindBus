import Taro from '@tarojs/taro'

const isWeapp = process.env.TARO_ENV === 'weapp'

export async function callFunction<T = any>(
  name: string,
  data?: Record<string, any>
): Promise<T> {
  // Conectar ao backend local na porta 8002
  const url = `http://127.0.0.1:8002/api/${name.replace('/', '')}`;
  const response = await fetch(url, {
    method: data ? 'POST' : 'GET',
    headers: { 'Content-Type': 'application/json' },
    body: data ? JSON.stringify(data) : undefined,
  });

  if (!response.ok) {
    console.error(`[Backend] ${name} failed:`, response.statusText);
    throw new Error(`[Backend] ${name} failed: ${response.statusText}`);
  }

  return response.json();
}

export function getDatabase() {
  if (!isWeapp) {
    return null
  }
  return Taro.cloud.database()
}
