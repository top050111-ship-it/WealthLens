// Keep aligned with backend/app/password_policy.py. Decryption of existing vaults is unchanged.
const common = new Set(['passwordpassword', '123456789012', '1234567890123456', 'qwertyuiop12', '111111111111', '000000000000', '비밀번호비밀번호'])
export const commonPassword = (value: string) => common.has(value.normalize('NFC').trim().toLocaleLowerCase('en-US'))
