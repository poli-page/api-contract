export async function verifyFile(path: string): Promise<string> {
	return path;
}

export const verifyBytes = async (bytes: Uint8Array): Promise<number> => bytes.length;
