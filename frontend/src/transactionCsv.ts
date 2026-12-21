import { t as tr } from './i18n'
export const transactionCsvLimit=8*1024*1024
export function decodeTransactionCsv(buffer:ArrayBuffer):string{
 if(buffer.byteLength>transactionCsvLimit)throw Error(tr("CSV는8MiB·5000행 이하여야 합니다."))
 let text:string
 try{text=new TextDecoder('utf-8',{fatal:true}).decode(buffer)}catch{throw Error(tr("UTF-8로 변환해 다시 저장하세요. EUC-KR 파일은 거부합니다."))}
 if(text.includes('\uFFFD')||text.includes('\0'))throw Error(tr("손상된 문자/널 문자가 있습니다. 원본을 UTF-8로 다시 저장하세요."))
 return text
}
